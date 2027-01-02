import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export interface IntegerUnattendedScope {
  siteId: IntegerWireId
  launchId: string
}
export const UNATTENDED_OWNERS = [
  'quick_ping', 'syslog', 'heartbeat', 'fit_ap_optical', 'switch_lldp',
  'switch_port_inventory', 'ac_fit_ap_resources', 'mr_mesh_link', 'ac_mesh_link', 'config_snapshot', 'device_diagnostic',
] as const
export type UnattendedOwner = typeof UNATTENDED_OWNERS[number]
type IntegerUnattendedRunOwner = UnattendedOwner | 'mr_mesh_switch_history' | 'mr_channel_busy' | 'mr_radio_statistics'
const OWNER_STATES = [
  'NOT_CONFIGURED', 'NOT_STARTED', 'ATTEMPTED', 'OWNED', 'QUEUED', 'BUSY', 'UNKNOWN',
  'READY', 'RUNNING', 'PARTIAL', 'STOPPED', 'UNAVAILABLE', 'COMPLETED', 'CANCELLED', 'FAILED', 'DRAIN_UNCONFIRMED',
] as const
const DRAIN_STATES = ['NOT_CONFIGURED', 'NOT_PROBED', 'DRAINED', 'UNCONFIRMED', 'FINALIZATION_FAILED'] as const
const STATES = ['EMPTY', 'OPEN', 'DRAIN_PENDING', 'DRAINED', 'DRAIN_FAILED'] as const
const AVAILABILITY = ['EMPTY', 'PARTIAL', 'ALL_CONFIGURED'] as const
export interface IntegerUnattendedOwnerStatus {
  configured: boolean
  state: typeof OWNER_STATES[number]
  drain: typeof DRAIN_STATES[number]
}
const RESERVED_OWNERS = ['quick_ping', 'heartbeat', 'mr_mesh_link', 'mr_radio_statistics', 'ac_fit_ap_resources',
  'switch_lldp', 'switch_port_inventory', 'fit_ap_optical', 'ac_mesh_link'] as const
const SWITCH_CYCLE_OWNERS = { SWITCH_LLDP: 'switch_lldp', SWITCH_PORT_INVENTORY: 'switch_port_inventory' } as const
const ROUND_RESULT_OWNERS = ['quick_ping', 'heartbeat', 'ac_fit_ap_resources', 'switch_collection', 'fit_ap_optical', 'ac_mesh_link', 'mr_radio_statistics'] as const
export type IntegerUnattendedReservedOwner = typeof RESERVED_OWNERS[number]
export interface IntegerMrMeshCycleStatus {
  cycle_id: string | null
  state: 'idle' | 'starting' | 'preparing' | 'running' | 'waiting' | 'stopping' | 'stopped' | 'partial' | 'failed' | 'round_limit' | 'drain_unconfirmed'
  active: boolean
  target: {device_id:IntegerWireId;address_id:IntegerWireId;role:'PRIMARY'|'BACKUP';address:string} | null
  period_seconds: number | null
  rounds_started: number
  rounds_completed: number
  failure_reason: string | null
  last: {task_id:IntegerWireId;session_id:IntegerWireId;outcome:'OBSERVED'|'RAW_ONLY'|'FAILED'|'CANCELLED';fact_count:number|null;raw_receipt_sha256:string|null;observed_at_ns:string|null} | null
  members?: IntegerMrMeshCycleStatus[]
}
export interface IntegerUnattendedStatus {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  state: typeof STATES[number]
  availability: typeof AVAILABILITY[number]
  terminal_for_launch: boolean
  aggregate_start_available: boolean
  aggregate_request_pending?: boolean
  prior_trackside_drain_unconfirmed?: true
  ground_syslog_run?: {run_id:IntegerWireId;session_id:IntegerWireId;state:'STOP_AVAILABLE'|'UNCONFIRMED'|'ARCHIVED'}
  ground_syslog_terminal_recovery?: {
    run_id: IntegerWireId; session_id: IntegerWireId
    state: 'RETRY_AVAILABLE' | 'RECOVERED'; previous_drain: 'FINALIZATION_FAILED'
    origin?: 'INDEPENDENT'
  }
  aggregate_reserved_owners?: IntegerUnattendedReservedOwner[]
  switch_cycle_operations?: IntegerUnattendedSwitchTarget['operation'][]
  mr_mesh_cycle?: IntegerMrMeshCycleStatus | null
  live_targets?: IntegerUnattendedLiveTarget[]
  heartbeat_batch?: {
    active: boolean
    round: number
    state: 'READY'|'QUEUED'|'RUNNING'|'COMPLETED'|'PARTIAL'|'CANCELLED'|'FAILED'|'DRAIN_UNCONFIRMED'
    complete_windows: boolean
    items: Array<{
      device_id: IntegerWireId; address_id: IntegerWireId; address:string|null; role:'PRIMARY'|'BACKUP'|null
      state: 'NOT_STARTED'|'QUEUED'|'RUNNING'|'COMPLETED'|'PARTIAL'|'CANCELLED'|'UNCONFIRMED'|'DRAIN_UNCONFIRMED'
      reason:string|null; run_id:IntegerWireId|null; task_count:number|null; observed:number|null
      raw_only:number|null; unobserved:number|null; failed:number|null; pending:number|null
    }>
  }
  cycle?: {
    active: boolean
    state: 'IDLE' | 'RUNNING' | 'WAITING' | 'STOPPING' | 'STOPPED' | 'FAILED'
    period_seconds: number | null
    generation?: number
    local_stop_available?: boolean
    local_stop_pending?: boolean
    syslog_ownership?: 'NONE'|'OWNED'|'RETAINED_INDEPENDENT'
    rounds_started: number
    rounds_completed: number
    last_execution_time_ns?: string | null
    next_eligible_time_ns?: string | null
    last_results: Array<{owner:typeof ROUND_RESULT_OWNERS[number];status:'COMPLETED'|'PARTIAL'|'CANCELLED'|'UNCONFIRMED'|'QUEUED'}>
    fault: string | null
  }
  owners: Record<UnattendedOwner, IntegerUnattendedOwnerStatus>
}

function scopePath(scope: IntegerUnattendedScope, operation: 'status' | 'stop' | 'tasks' | 'start' | 'live-summary' | 'plan' | 'plan/pause' | 'plan/resume' | 'plan/executions' | 'cycle/stop'): string {
  const siteId = String(scope.siteId)
  if ((typeof scope.siteId === 'number' && !Number.isSafeInteger(scope.siteId))
    || !validIntegerId(siteId) || siteId !== siteId.trim()
    || scope.launchId.length !== 32 || !/^[0-9a-f]{32}$/.test(scope.launchId)) {
    throw new Error('无人值守当前局点或 Launch ID 无效')
  }
  return `/api/v2/integer/unattended/${operation}?${new URLSearchParams({ site_id: siteId, launch_id: scope.launchId })}`
}

function validate(scope: IntegerUnattendedScope, result: IntegerUnattendedStatus): IntegerUnattendedStatus {
  if (!result || result.model !== 'netconsole-v2-integer' || result.schema_version !== 1
    || integerQuickPingIdText(result.site_id) !== String(scope.siteId) || result.launch_id !== scope.launchId
    || !STATES.includes(result.state) || !AVAILABILITY.includes(result.availability)
    || typeof result.terminal_for_launch !== 'boolean' || typeof result.aggregate_start_available !== 'boolean'
    || (result.aggregate_request_pending !== undefined && typeof result.aggregate_request_pending !== 'boolean')
    || !result.owners || Object.keys(result.owners).length !== UNATTENDED_OWNERS.length) {
    throw new Error('Host 返回的无人值守状态或作用域无效')
  }
  let configured = 0
  for (const name of UNATTENDED_OWNERS) {
    const owner = result.owners[name]
    if (!owner || typeof owner.configured !== 'boolean' || !OWNER_STATES.includes(owner.state)
      || !DRAIN_STATES.includes(owner.drain)
      || (owner.configured ? owner.state === 'NOT_CONFIGURED' || owner.drain === 'NOT_CONFIGURED'
        : owner.state !== 'NOT_CONFIGURED' || owner.drain !== 'NOT_CONFIGURED')) {
      throw new Error('Host 返回的采集所有者状态无效')
    }
    if (owner.configured) configured++
  }
  const availability = configured === 0 ? 'EMPTY' : configured === UNATTENDED_OWNERS.length ? 'ALL_CONFIGURED' : 'PARTIAL'
  const priorTracksidePending = result.prior_trackside_drain_unconfirmed === true
  if ((result.aggregate_request_pending && (result.aggregate_start_available || result.state==='DRAINED'||result.state==='DRAIN_FAILED')) || (result.aggregate_start_available && (result.state !== 'OPEN' || !result.owners.quick_ping.configured || !result.owners.heartbeat.configured || !result.owners.syslog.configured)) || result.availability !== availability
    || (configured === 0) !== (result.state === 'EMPTY' || priorTracksidePending)
    || (result.prior_trackside_drain_unconfirmed !== undefined
      && (!priorTracksidePending || result.state !== 'DRAIN_PENDING' || result.aggregate_request_pending))
    || (result.state !== 'EMPTY' && result.terminal_for_launch !== (result.state !== 'OPEN'))
    || (result.state === 'DRAINED' && UNATTENDED_OWNERS.some(name => {
      const owner = result.owners[name]
      return owner.configured && owner.drain !== 'DRAINED'
    }))
    || (result.state === 'DRAIN_FAILED' && !UNATTENDED_OWNERS.some(name => result.owners[name].drain === 'FINALIZATION_FAILED'))) {
    throw new Error('Host 返回的无人值守终止状态不一致')
  }
  if (result.live_targets !== undefined && (!Array.isArray(result.live_targets) || result.live_targets.length>128
    || result.live_targets.some(item=>!validLiveTarget(item))
    || new Set(result.live_targets.map(liveTargetKey)).size!==result.live_targets.length)) throw new Error('实时采集选择范围未确认')
  const cycle = result.cycle
  const cycleReserved = cycle?.active || cycle?.local_stop_pending || cycle?.local_stop_available
  const reserved = result.aggregate_reserved_owners
  const meshCycle = result.mr_mesh_cycle
  if (meshCycle !== undefined && meshCycle !== null
    && (!validMrMeshCycle(meshCycle) || (meshCycle.active && !result.owners.mr_mesh_link.configured)))
    throw new Error('MR Mesh cycle status is invalid')
  if (reserved !== undefined && (!Array.isArray(reserved) || reserved.length>RESERVED_OWNERS.length
    || reserved.some(owner=>!RESERVED_OWNERS.includes(owner))
    || new Set(reserved).size!==reserved.length
    || reserved.some(owner=>!result.owners[owner === 'mr_radio_statistics' ? 'mr_mesh_link' : owner].configured)
    || (cycleReserved && reserved.length===0)
    || (reserved.length>0 && !result.aggregate_request_pending && !cycleReserved))) throw new Error('无人值守预约所有者范围未确认')
  const switchOperations = result.switch_cycle_operations
  if (switchOperations !== undefined && (!Array.isArray(switchOperations)
    || new Set(switchOperations).size !== switchOperations.length
    || switchOperations.some(operation => typeof operation !== 'string' || !Object.hasOwn(SWITCH_CYCLE_OWNERS, operation)
      || !result.owners[SWITCH_CYCLE_OWNERS[operation]].configured))) {
    throw new Error('Host returned invalid switch cycle capabilities')
  }
  const groundSyslog=result.ground_syslog_run
  if(groundSyslog!==undefined && (!groundSyslog || !integerQuickPingIdText(groundSyslog.run_id) || !integerQuickPingIdText(groundSyslog.session_id)
    || !['STOP_AVAILABLE','UNCONFIRMED','ARCHIVED'].includes(groundSyslog.state)
    || (result.state !== 'OPEN' && !(result.state === 'DRAINED' && groundSyslog.state === 'ARCHIVED'))
    || result.aggregate_request_pending || cycleReserved || !result.owners.syslog.configured))
    throw new Error('本计划 Syslog 运行身份未确认')
  const recovery = result.ground_syslog_terminal_recovery
  if (recovery !== undefined && (!recovery || !integerQuickPingIdText(recovery.run_id) || !integerQuickPingIdText(recovery.session_id)
    || recovery.previous_drain !== 'FINALIZATION_FAILED' || !result.owners.syslog.configured
    || (recovery.origin !== undefined && recovery.origin !== 'INDEPENDENT')
    || result.cycle?.active || result.cycle?.local_stop_pending
    || UNATTENDED_OWNERS.some(name => name !== 'syslog' && result.owners[name].configured && result.owners[name].drain !== 'DRAINED')
    || !(recovery.state === 'RETRY_AVAILABLE' && result.state === 'DRAIN_FAILED' && result.owners.syslog.drain === 'FINALIZATION_FAILED'
      || recovery.state === 'RECOVERED' && result.state === 'DRAINED' && (recovery.origin === 'INDEPENDENT'
        ? groundSyslog === undefined
        : groundSyslog?.state === 'ARCHIVED'
          && integerQuickPingIdText(groundSyslog.run_id) === integerQuickPingIdText(recovery.run_id)
          && integerQuickPingIdText(groundSyslog.session_id) === integerQuickPingIdText(recovery.session_id))))) {
    throw new Error('Syslog 终态恢复证据未确认')
  }
  const hbBatch = result.heartbeat_batch
  if (hbBatch !== undefined) {
    const count = (value:number|null)=>value===null || Number.isSafeInteger(value) && value>=0 && value<=64
    const balanced = (item: NonNullable<IntegerUnattendedStatus['heartbeat_batch']>['items'][number])=>{
      const metrics=[item.observed,item.raw_only,item.unobserved,item.failed,item.pending]
      if (item.task_count===null) return metrics.every(value=>value===null) && !['COMPLETED','PARTIAL'].includes(item.state)
      if (item.run_id===null || metrics.some(value=>value===null) || metrics.reduce<number>((sum,value)=>sum+(value??0),0)!==item.task_count) return false
      if (['NOT_STARTED','QUEUED'].includes(item.state)) return false
      if (item.state==='COMPLETED') return item.observed===item.task_count && item.observed>0
      if (item.state==='PARTIAL') return !!item.observed && item.observed<item.task_count && item.failed===0 && item.pending===0
      return true
    }
    if (!hbBatch || typeof hbBatch.active !== 'boolean' || !Number.isSafeInteger(hbBatch.round) || hbBatch.round<0
      || !['READY','QUEUED','RUNNING','COMPLETED','PARTIAL','CANCELLED','FAILED','DRAIN_UNCONFIRMED'].includes(hbBatch.state)
      || typeof hbBatch.complete_windows !== 'boolean' || !Array.isArray(hbBatch.items) || hbBatch.items.length>64
      || hbBatch.items.some(item=>!item || integerQuickPingIdText(item.device_id)===null || integerQuickPingIdText(item.address_id)===null
        || !(item.address===null || typeof item.address==='string') || !(item.role===null || item.role==='PRIMARY' || item.role==='BACKUP')
        || !['NOT_STARTED','QUEUED','RUNNING','COMPLETED','PARTIAL','CANCELLED','UNCONFIRMED','DRAIN_UNCONFIRMED'].includes(item.state)
        || !(item.reason===null || typeof item.reason==='string') || !(item.run_id===null || integerQuickPingIdText(item.run_id)!==null)
        || ![item.task_count,item.observed,item.raw_only,item.unobserved,item.failed,item.pending].every(count) || !balanced(item))
      || new Set(hbBatch.items.map(item=>String(item.device_id)+'/'+String(item.address_id))).size!==hbBatch.items.length
      || (hbBatch.complete_windows && (!hbBatch.items.length || hbBatch.items.some(item=>!['COMPLETED','PARTIAL'].includes(item.state))))
      || (result.state==='DRAINED' && hbBatch.active)) throw new Error('Heartbeat 多地址状态未确认')
  }
  if (cycle !== undefined && (!cycle || typeof cycle.active !== 'boolean'
    || !['IDLE','RUNNING','WAITING','STOPPING','STOPPED','FAILED'].includes(cycle.state)
    || !(cycle.period_seconds === null || Number.isInteger(cycle.period_seconds) && cycle.period_seconds >= 1 && cycle.period_seconds <= 3600)
    || !Number.isSafeInteger(cycle.rounds_started) || cycle.rounds_started < 0
    || !Number.isSafeInteger(cycle.rounds_completed) || cycle.rounds_completed < 0 || cycle.rounds_completed > cycle.rounds_started
    || !Array.isArray(cycle.last_results) || cycle.last_results.length > ROUND_RESULT_OWNERS.length
    || new Set(cycle.last_results.map(item => item.owner)).size !== cycle.last_results.length
    || cycle.last_results.some(item => !ROUND_RESULT_OWNERS.includes(item.owner)
      || (!['COMPLETED','PARTIAL','CANCELLED','UNCONFIRMED'].includes(item.status)
        && !((item.owner === 'ac_mesh_link' || item.owner === 'mr_radio_statistics') && item.status === 'QUEUED')))
    || !(cycle.fault === null || typeof cycle.fault === 'string')
    || (cycle.active && cycle.period_seconds === null)
    || (cycle.generation !== undefined && (!Number.isSafeInteger(cycle.generation) || cycle.generation < 0))
    || (cycle.local_stop_available !== undefined && typeof cycle.local_stop_available !== 'boolean')
    || (cycle.local_stop_pending !== undefined && typeof cycle.local_stop_pending !== 'boolean')
    || (cycle.syslog_ownership !== undefined && !['NONE','OWNED','RETAINED_INDEPENDENT'].includes(cycle.syslog_ownership))
    || (cycle.local_stop_available && (!(cycle.generation && cycle.generation > 0)
      || (!cycle.active && !cycle.local_stop_pending && cycle.state !== 'FAILED') || result.terminal_for_launch))
    || (cycle.local_stop_pending && cycle.state !== 'STOPPING')
    || (cycleReserved && result.aggregate_start_available)
    || (result.state === 'DRAINED' && (cycle.active||cycle.local_stop_pending)))) throw new Error('无人值守续轮状态未确认')
  return result
}

function validMrMeshCycle(cycle: IntegerMrMeshCycleStatus): boolean {
  if (!cycle || typeof cycle !== 'object') return false
  const targetValid = cycle.target === null || (!!cycle.target
    && integerQuickPingIdText(cycle.target.device_id) !== null
    && integerQuickPingIdText(cycle.target.address_id) !== null
    && ['PRIMARY', 'BACKUP'].includes(cycle.target.role)
    && typeof cycle.target.address === 'string')
  const lastValid = cycle.last === null || (!!cycle.last
    && integerQuickPingIdText(cycle.last.task_id) !== null
    && integerQuickPingIdText(cycle.last.session_id) !== null
    && ['OBSERVED', 'RAW_ONLY', 'FAILED', 'CANCELLED'].includes(cycle.last.outcome)
    && (cycle.last.fact_count === null || Number.isSafeInteger(cycle.last.fact_count) && cycle.last.fact_count >= 0)
    && (cycle.last.raw_receipt_sha256 === null || /^[a-f0-9]{64}$/.test(cycle.last.raw_receipt_sha256))
    && (cycle.last.observed_at_ns === null || /^\d+$/.test(cycle.last.observed_at_ns)))
  const valid = typeof cycle.active === 'boolean'
    && ['idle', 'starting', 'preparing', 'running', 'waiting', 'stopping', 'stopped', 'partial', 'failed', 'round_limit', 'drain_unconfirmed'].includes(cycle.state)
    && (cycle.cycle_id === null || /^[a-f0-9]{32}$/.test(cycle.cycle_id))
    && (cycle.period_seconds === null || Number.isSafeInteger(cycle.period_seconds) && cycle.period_seconds >= 5 && cycle.period_seconds <= 3600)
    && Number.isSafeInteger(cycle.rounds_started) && cycle.rounds_started >= 0
    && Number.isSafeInteger(cycle.rounds_completed) && cycle.rounds_completed >= 0 && cycle.rounds_completed <= cycle.rounds_started
    && (cycle.failure_reason === null || typeof cycle.failure_reason === 'string')
    && targetValid && lastValid
    && (cycle.members === undefined || Array.isArray(cycle.members) && cycle.members.length === 2
      && cycle.members.every(member => member.members === undefined && validMrMeshCycle(member)))
  return valid
}

async function requestStatus(
  scope: IntegerUnattendedScope, operation: 'status' | 'stop', signal?: AbortSignal,
): Promise<IntegerUnattendedStatus> {
  return validate(scope, await apiRequest<IntegerUnattendedStatus>(scopePath(scope, operation), {
    ...(operation === 'stop' ? { method: 'POST' } : {}), signal, coalesce: false,
  }))
}

export function isExactGroundSyslogTerminalRecovery(previous: IntegerUnattendedStatus, current: IntegerUnattendedStatus): boolean {
  const before = previous.ground_syslog_terminal_recovery
  const after = current.ground_syslog_terminal_recovery
  return previous.state === 'DRAIN_FAILED' && previous.terminal_for_launch
    && current.state === 'DRAINED' && current.terminal_for_launch
    && String(previous.site_id) === String(current.site_id) && previous.launch_id === current.launch_id
    && before?.state === 'RETRY_AVAILABLE' && after?.state === 'RECOVERED'
    && before.origin === after.origin
    && String(before.run_id) === String(after.run_id) && String(before.session_id) === String(after.session_id)
}

export function getIntegerUnattendedStatus(scope: IntegerUnattendedScope, signal?: AbortSignal) {
  return requestStatus(scope, 'status', signal)
}

export function stopIntegerUnattended(scope: IntegerUnattendedScope, signal?: AbortSignal) {
  return requestStatus(scope, 'stop', signal)
}

export async function stopIntegerUnattendedFinitePlan(scope:IntegerUnattendedScope,generation:number,signal?:AbortSignal) {
  if(!Number.isSafeInteger(generation)||generation<1) throw new Error('当前监测计划未确认')
  const status=validate(scope,await apiRequest<IntegerUnattendedStatus>(scopePath(scope,'cycle/stop'),{
    method:'POST',body:JSON.stringify({generation}),signal,coalesce:false,
  }))
  if(status.cycle?.generation!==generation || !(status.cycle.local_stop_pending || status.cycle.state==='STOPPED'))
    throw new Error('当前监测计划排空尚未确认')
  return status
}

export interface IntegerUnattendedTaskEvidence {
  task_id: IntegerWireId
  session_id: IntegerWireId
  persisted_state: 'ADMITTED' | 'DISPATCH_CLAIMED' | 'COMPLETED' | 'FAILED' | 'PREPARATION_ABANDONED'
  fact_evidence: 'NOT_COMPLETED' | 'UNCONFIRMED' | 'VERIFIED'
  verified_facts: 3 | null
  raw_receipt_sha256?: string | null
}
export interface IntegerUnattendedTasks extends IntegerUnattendedStatus {
  coverage: 'CURRENT_HOST_BOUND_ONLY'
  heartbeat_batch_windows?: Array<{run_id:IntegerWireId;address:string;role:'PRIMARY'|'BACKUP';state:string;individual_stop_available:boolean}>
  mesh_tasks?: Array<{task_id:IntegerWireId;session_id:IntegerWireId;operation:'MR_MESH_LINK'|'AC_MESH_LINK';state:'ADMITTED'|'DISPATCH_CLAIMED'|'RUNNING'|'COMPLETED'|'RAW_ONLY'|'FAILED'|'CANCELLED'|'DRAIN_UNCONFIRMED';outcome:'OBSERVED'|'RAW_ONLY'|'FAILED'|'CANCELLED'|'DRAIN_UNCONFIRMED'|null;fact_count:number|null;raw_receipt_sha256?:string|null;individual_cancel_available:boolean;target:{device_id:IntegerWireId;address_id:IntegerWireId;address:string;role:'PRIMARY'|'BACKUP'}}>
  switch_port_tasks?: Array<{task_id:IntegerWireId;session_id:IntegerWireId;operation:'SWITCH_PORT_INVENTORY';state:string;outcome:string|null;fact_count:number|null;raw_receipt_sha256?:string|null;individual_cancel_available:boolean;target:{address:string;role:'PRIMARY'|'BACKUP'}}>
  optical_tasks?: Array<{task_id:IntegerWireId;session_id:IntegerWireId;operation:'FIT_AP_OPTICAL';state:string;outcome:string|null;fact_count:number|null;raw_receipt_sha256?:string|null;individual_cancel_available:boolean;
    preparation?:{batch_id:string;address:string;role:'PRIMARY'|'BACKUP';terminal_unconfirmed:boolean;recovery_available:boolean}}>
  quick_ping_batch_tasks?: Array<{task_id:IntegerWireId;session_id:IntegerWireId;operation:'QUICK_PING';state:'ADMITTED'|'DISPATCH_CLAIMED'|'COMPLETED'|'CANCELLED'|'FAILED'|'PREPARATION_ABANDONED';native_outcome:string;fact_count?:number|null;raw_receipt_sha256?:string|null;individual_cancel_available:boolean}>
  quick_ping_task: {
    status: 'NOT_BOUND' | 'NOT_AUTHORIZED' | 'BUSY' | 'UNAVAILABLE' | 'READ'
    task: IntegerUnattendedTaskEvidence | null
  }
  other_runs: Array<{
    owner: IntegerUnattendedRunOwner
    identity_origin: 'HOST_BOUND_RUN' | 'HOST_BOUND_SESSION'
    run_id: IntegerWireId | null
    session_id: IntegerWireId | null
    selected_target?: {device_id:IntegerWireId; address_id:IntegerWireId}
    tasks_binding: 'NOT_STARTED' | 'READ' | 'UNAVAILABLE'
    tasks_total_count?: number
    tasks_has_more?: boolean
    individual_stop_available?: boolean
    target?: {address:string;role:'PRIMARY'|'BACKUP'}
    tasks: Array<{
      task_id: IntegerWireId
      session_id: IntegerWireId
      operation: 'HEARTBEAT' | 'SYSLOG' | 'MR_MESH_LINK' | 'MR_MESH_SWITCH_HISTORY' | 'MR_CHANNEL_BUSY' | 'MR_RADIO_STATISTICS' | 'AC_MESH_LINK' | 'FIT_AP_OPTICAL' | 'AC_FIT_AP_RESOURCES' | 'SWITCH_LLDP' | 'SWITCH_PORT_INVENTORY' | 'CONFIG_SNAPSHOT' | 'DEVICE_DIAGNOSTIC'
      state: 'ADMITTED' | 'DISPATCH_CLAIMED' | 'RUNNING' | 'COMPLETED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED'
      outcome: 'OBSERVED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED' | null
      fact_count: number | null
      raw_receipt_sha256?: string | null
      individual_cancel_available?: boolean
    }>
  }>
}

export async function getIntegerUnattendedTasks(
  scope: IntegerUnattendedScope, signal?: AbortSignal,
): Promise<IntegerUnattendedTasks> {
  const result = await apiRequest<IntegerUnattendedTasks>(scopePath(scope, 'tasks'), { signal, coalesce: false })
  validate(scope, result)
  if(result.heartbeat_batch_windows!==undefined&&(!Array.isArray(result.heartbeat_batch_windows)||result.heartbeat_batch_windows.length>64||new Set(result.heartbeat_batch_windows.map(run=>String(run.run_id))).size!==result.heartbeat_batch_windows.length||result.heartbeat_batch_windows.some(run=>integerQuickPingIdText(run.run_id)===null||typeof run.address!=='string'||!['PRIMARY','BACKUP'].includes(run.role)||typeof run.state!=='string'||typeof run.individual_stop_available!=='boolean')))throw new Error('Heartbeat 多地址窗口范围未确认')
  if(result.mesh_tasks!==undefined&&(!Array.isArray(result.mesh_tasks)||result.mesh_tasks.length>6||
    new Set(result.mesh_tasks.map(task=>String(task.task_id))).size!==result.mesh_tasks.length||
    result.mesh_tasks.some(task=>integerQuickPingIdText(task.task_id)===null||integerQuickPingIdText(task.session_id)===null||
      !['MR_MESH_LINK','AC_MESH_LINK'].includes(task.operation)||!result.owners[task.operation==='MR_MESH_LINK'?'mr_mesh_link':'ac_mesh_link'].configured||!['ADMITTED','DISPATCH_CLAIMED','RUNNING','COMPLETED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(task.state)||
      !(task.outcome===null||['OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(task.outcome))||
      !(task.fact_count===null||Number.isSafeInteger(task.fact_count)&&task.fact_count>=0)||typeof task.individual_cancel_available!=='boolean'||
      !task.target||integerQuickPingIdText(task.target.device_id)===null||integerQuickPingIdText(task.target.address_id)===null||typeof task.target.address!=='string'||!['PRIMARY','BACKUP'].includes(task.target.role))))throw new Error('MESH 多目标持久任务范围未确认')
  if(result.switch_port_tasks!==undefined&&(!Array.isArray(result.switch_port_tasks)||result.switch_port_tasks.length>3||
    new Set(result.switch_port_tasks.map(task=>String(task.task_id))).size!==result.switch_port_tasks.length||
    result.switch_port_tasks.some(task=>integerQuickPingIdText(task.task_id)===null||integerQuickPingIdText(task.session_id)===null||
      task.operation!=='SWITCH_PORT_INVENTORY'||!['ADMITTED','DISPATCH_CLAIMED','RUNNING','COMPLETED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(task.state)||
      !(task.outcome===null||['OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(task.outcome))||
      !(task.fact_count===null||Number.isSafeInteger(task.fact_count)&&task.fact_count>=0)||typeof task.individual_cancel_available!=='boolean'||
      !task.target||typeof task.target.address!=='string'||!['PRIMARY','BACKUP'].includes(task.target.role))))throw new Error('交换机端口持久任务范围未确认')
  if(result.optical_tasks!==undefined&&(!Array.isArray(result.optical_tasks)||result.optical_tasks.length>64||
    new Set(result.optical_tasks.map(task=>String(task.task_id))).size!==result.optical_tasks.length||
    result.optical_tasks.some(task=>integerQuickPingIdText(task.task_id)===null||integerQuickPingIdText(task.session_id)===null||
      task.operation!=='FIT_AP_OPTICAL'||!['ADMITTED','DISPATCH_CLAIMED','RUNNING','COMPLETED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(task.state)||
      !(task.outcome===null||['OBSERVED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED'].includes(task.outcome))||
      !(task.fact_count===null||Number.isSafeInteger(task.fact_count)&&task.fact_count>=0)||typeof task.individual_cancel_available!=='boolean'||
      (task.raw_receipt_sha256!=null&&(typeof task.raw_receipt_sha256!=='string'||!/^[a-f0-9]{64}$/.test(task.raw_receipt_sha256)||
        task.state==='FAILED'&&(task.outcome!=='FAILED'||task.fact_count!==null||task.individual_cancel_available)))||
      (task.preparation!==undefined&&(!task.preparation||typeof task.preparation.batch_id!=='string'||!/^[a-f0-9]{32}$/.test(task.preparation.batch_id)||
        typeof task.preparation.address!=='string'||task.preparation.address.length>45||!/^[0-9a-fA-F:.]+$/.test(task.preparation.address)||
        !['PRIMARY','BACKUP'].includes(task.preparation.role)||typeof task.preparation.terminal_unconfirmed!=='boolean'||typeof task.preparation.recovery_available!=='boolean'||
        task.individual_cancel_available||task.fact_count!==null||task.raw_receipt_sha256!=null||
        !(task.state==='FAILED'&&task.outcome==='FAILED'||task.state==='ADMITTED'&&task.outcome===null&&task.preparation.terminal_unconfirmed)||
        (task.preparation.recovery_available&&!task.preparation.terminal_unconfirmed))))))throw new Error('FIT-AP 光衰持久任务范围未确认')
  if(result.quick_ping_batch_tasks!==undefined&&(!Array.isArray(result.quick_ping_batch_tasks)||result.quick_ping_batch_tasks.length>65||new Set(result.quick_ping_batch_tasks.map(task=>String(task.task_id))).size!==result.quick_ping_batch_tasks.length||result.quick_ping_batch_tasks.some(task=>integerQuickPingIdText(task.task_id)===null||integerQuickPingIdText(task.session_id)===null||task.operation!=='QUICK_PING'||!['ADMITTED','DISPATCH_CLAIMED','COMPLETED','CANCELLED','FAILED','PREPARATION_ABANDONED'].includes(task.state)||typeof task.native_outcome!=='string'||typeof task.individual_cancel_available!=='boolean')))throw new Error('Quick Ping 持久任务范围未确认')
  const evidence = result.quick_ping_task
  if (result.coverage !== 'CURRENT_HOST_BOUND_ONLY' || !evidence
    || !['NOT_BOUND', 'NOT_AUTHORIZED', 'BUSY', 'UNAVAILABLE', 'READ'].includes(evidence.status)
    || (evidence.status === 'READ') !== (evidence.task !== null) || !Array.isArray(result.other_runs)
    || result.other_runs.length > 12) {
    throw new Error('Host 返回的当前任务证据无效')
  }
  const task = evidence.task
  if (task !== null && (!task || integerQuickPingIdText(task.task_id) === null
    || integerQuickPingIdText(task.session_id) === null
    || !['ADMITTED', 'DISPATCH_CLAIMED', 'COMPLETED', 'FAILED', 'PREPARATION_ABANDONED'].includes(task.persisted_state)
    || (task.persisted_state === 'COMPLETED'
      ? !['VERIFIED', 'UNCONFIRMED'].includes(task.fact_evidence) : task.fact_evidence !== 'NOT_COMPLETED')
    || task.verified_facts !== (task.fact_evidence === 'VERIFIED' ? 3 : null))) {
    throw new Error('Host 返回的 Quick Ping 任务或 Facts 证据无效')
  }
  const owners = new Set<string>()
  const runOperations: Partial<Record<IntegerUnattendedRunOwner, string>> = {
    heartbeat:'HEARTBEAT',syslog:'SYSLOG',mr_mesh_link:'MR_MESH_LINK',mr_mesh_switch_history:'MR_MESH_SWITCH_HISTORY',
    mr_channel_busy:'MR_CHANNEL_BUSY',mr_radio_statistics:'MR_RADIO_STATISTICS',ac_mesh_link:'AC_MESH_LINK',fit_ap_optical:'FIT_AP_OPTICAL',
    ac_fit_ap_resources:'AC_FIT_AP_RESOURCES',switch_lldp:'SWITCH_LLDP',switch_port_inventory:'SWITCH_PORT_INVENTORY',
    config_snapshot:'CONFIG_SNAPSHOT',device_diagnostic:'DEVICE_DIAGNOSTIC',
  }
  for (const run of result.other_runs) {
    if (!run) throw new Error('Host returned an empty task run')
    const configuredOwner: UnattendedOwner = run.owner === 'mr_mesh_switch_history' || run.owner === 'mr_channel_busy' || run.owner === 'mr_radio_statistics'
      ? 'mr_mesh_link' : run.owner as UnattendedOwner
    if (!['heartbeat', 'syslog', 'mr_mesh_link', 'mr_mesh_switch_history', 'mr_channel_busy', 'mr_radio_statistics', 'ac_mesh_link', 'fit_ap_optical', 'ac_fit_ap_resources', 'switch_lldp', 'switch_port_inventory', 'config_snapshot', 'device_diagnostic'].includes(run.owner) || owners.has(run.owner)
      || !result.owners[configuredOwner].configured
      || (run.owner==='mr_mesh_switch_history'&&(!run.selected_target||integerQuickPingIdText(run.selected_target.device_id)===null||integerQuickPingIdText(run.selected_target.address_id)===null)) || run.identity_origin !== (['mr_mesh_link', 'mr_mesh_switch_history', 'mr_channel_busy', 'mr_radio_statistics', 'ac_mesh_link', 'fit_ap_optical', 'ac_fit_ap_resources', 'switch_lldp', 'switch_port_inventory', 'config_snapshot', 'device_diagnostic'].includes(run.owner) ? 'HOST_BOUND_SESSION' : 'HOST_BOUND_RUN')
      || !['NOT_STARTED', 'READ', 'UNAVAILABLE'].includes(run.tasks_binding)
      || (run.individual_stop_available!==undefined&&(!['heartbeat','syslog'].includes(run.owner)||typeof run.individual_stop_available!=='boolean'||run.owner==='heartbeat'&&(!run.target||typeof run.target.address!=='string'||!['PRIMARY','BACKUP'].includes(run.target.role))))
      || !Array.isArray(run.tasks) || (run.tasks_binding !== 'READ' && run.tasks.length !== 0)
      || ((run.tasks_total_count !== undefined || run.tasks_has_more !== undefined)
        && (run.owner !== 'syslog' || run.tasks_binding !== 'READ' || !Number.isSafeInteger(run.tasks_total_count)
          || run.tasks_total_count! < run.tasks.length || run.tasks.length !== Math.min(128, run.tasks_total_count!)
          || run.tasks_has_more !== (run.tasks_total_count! > run.tasks.length)))
      || (['mr_mesh_link', 'mr_mesh_switch_history', 'mr_channel_busy', 'mr_radio_statistics', 'ac_mesh_link', 'fit_ap_optical', 'ac_fit_ap_resources', 'switch_lldp', 'switch_port_inventory', 'config_snapshot', 'device_diagnostic'].includes(run.owner) ? run.run_id !== null || run.tasks.length !== (run.tasks_binding === 'READ' ? 1 : 0) : integerQuickPingIdText(run.run_id) === null)
      || (run.owner === 'heartbeat' ? run.session_id !== null : integerQuickPingIdText(run.session_id) === null)
      || run.tasks.some(task => integerQuickPingIdText(task.task_id) === null
        || integerQuickPingIdText(task.session_id) === null
        || task.operation !== runOperations[run.owner]
        || (['mr_mesh_link', 'mr_mesh_switch_history', 'mr_channel_busy', 'mr_radio_statistics', 'ac_mesh_link', 'fit_ap_optical', 'ac_fit_ap_resources', 'switch_lldp', 'switch_port_inventory', 'config_snapshot', 'device_diagnostic'].includes(run.owner) && integerQuickPingIdText(task.session_id) !== integerQuickPingIdText(run.session_id))
        || !['ADMITTED', 'DISPATCH_CLAIMED', 'RUNNING', 'COMPLETED', 'RAW_ONLY', 'FAILED', 'CANCELLED', 'DRAIN_UNCONFIRMED'].includes(task.state)
        || !(task.outcome === null || ['OBSERVED', 'RAW_ONLY', 'FAILED', 'CANCELLED', 'DRAIN_UNCONFIRMED'].includes(task.outcome))
        || !(task.fact_count === null || Number.isSafeInteger(task.fact_count) && task.fact_count >= 0)
        || (task.individual_cancel_available !== undefined && (typeof task.individual_cancel_available !== 'boolean' || !['MR_MESH_LINK','MR_MESH_SWITCH_HISTORY','MR_CHANNEL_BUSY','MR_RADIO_STATISTICS','AC_MESH_LINK','AC_FIT_AP_RESOURCES','SWITCH_LLDP','SWITCH_PORT_INVENTORY','CONFIG_SNAPSHOT'].includes(task.operation))))) {
      throw new Error('Host 返回的运行标识或 Tasks 关联无效')
    }
    owners.add(run.owner)
  }
  return result
}

export async function cancelIntegerFiniteTask(scope:IntegerUnattendedScope, task:{taskId:string;sessionId:string;operation:string},signal?:AbortSignal){
  const siteId=String(scope.siteId)
  scopePath(scope,'tasks')
  if(!validIntegerId(task.taskId)||!validIntegerId(task.sessionId)||!['QUICK_PING','MR_MESH_LINK','MR_MESH_SWITCH_HISTORY','MR_CHANNEL_BUSY','MR_RADIO_STATISTICS','AC_MESH_LINK','AC_FIT_AP_RESOURCES','SWITCH_LLDP','SWITCH_PORT_INVENTORY','CONFIG_SNAPSHOT','FIT_AP_OPTICAL'].includes(task.operation))throw new Error('无效的当前有限采集任务')
  const query=new URLSearchParams({site_id:siteId,launch_id:scope.launchId,session_id:task.sessionId,operation:task.operation})
  const result=await apiRequest<{site_id:IntegerWireId;launch_id:string;task_id:IntegerWireId;session_id:IntegerWireId;operation:string;state:string;drain:'DRAINED'|'DRAIN_PENDING'}>(
    `/api/v2/integer/unattended/tasks/${encodeURIComponent(task.taskId)}/cancel?${query}`,{method:'POST',signal,coalesce:false})
  if(String(result.site_id)!==siteId||result.launch_id!==scope.launchId||String(result.task_id)!==task.taskId||String(result.session_id)!==task.sessionId||result.operation!==task.operation
    ||!['DRAINED','DRAIN_PENDING'].includes(result.drain)||!['ADMITTED','DISPATCH_CLAIMED','RUNNING','COMPLETED','RAW_ONLY','FAILED','CANCELLED','DRAIN_UNCONFIRMED','PREPARATION_ABANDONED'].includes(result.state)
    ||result.drain==='DRAINED'&&!(task.operation==='QUICK_PING'?['DISPATCH_CLAIMED','COMPLETED','CANCELLED','FAILED','PREPARATION_ABANDONED']:['COMPLETED','RAW_ONLY','FAILED','CANCELLED']).includes(result.state))throw new Error('单任务退出结果未确认')
  return result
}

export async function stopIntegerHeartbeatWindow(scope:IntegerUnattendedScope,runId:string,signal?:AbortSignal){
  scopePath(scope,'tasks')
  if(!validIntegerId(runId))throw new Error('无效的 Heartbeat 窗口')
  const query=new URLSearchParams({site_id:String(scope.siteId),launch_id:scope.launchId})
  const result=await apiRequest<{site_id:IntegerWireId;launch_id:string;run_id:IntegerWireId;drain:'DRAINED'|'DRAIN_PENDING';native_state:string}>(`/api/v2/integer/unattended/heartbeat-runs/${encodeURIComponent(runId)}/stop?${query}`,{method:'POST',signal,coalesce:false})
  if(String(result.site_id)!==String(scope.siteId)||result.launch_id!==scope.launchId||String(result.run_id)!==runId||!['DRAINED','DRAIN_PENDING'].includes(result.drain)||typeof result.native_state!=='string'||result.drain==='DRAINED'&&result.native_state==='DRAIN_UNCONFIRMED')throw new Error('Heartbeat 窗口退出未确认')
  return result
}

export async function stopIntegerSyslogRun(scope:IntegerUnattendedScope,runId:string,sessionId:string,signal?:AbortSignal){
  scopePath(scope,'tasks')
  if(!validIntegerId(runId)||!validIntegerId(sessionId))throw new Error('无效的 Syslog 统一任务')
  const query=new URLSearchParams({site_id:String(scope.siteId),launch_id:scope.launchId,session_id:sessionId})
  const result=await apiRequest<{site_id:IntegerWireId;launch_id:string;run_id:IntegerWireId;session_id:IntegerWireId;drain:'DRAINED'|'DRAIN_PENDING'|'DRAIN_FAILED';archive_confirmed:boolean}>(`/api/v2/integer/unattended/syslog-runs/${encodeURIComponent(runId)}/stop?${query}`,{method:'POST',signal,coalesce:false})
  if(String(result.site_id)!==String(scope.siteId)||result.launch_id!==scope.launchId||String(result.run_id)!==runId||String(result.session_id)!==sessionId||!['DRAINED','DRAIN_PENDING','DRAIN_FAILED'].includes(result.drain)||result.archive_confirmed!==(result.drain==='DRAINED'))throw new Error('Syslog 统一任务停止归档未确认')
  return result
}

export interface IntegerUnattendedMrRadioTarget extends IntegerUnattendedAcTarget { radio: 1 | 2 | 3 }
export interface IntegerUnattendedAcTarget {
  device_id: string
  address_id: string
  role: 'PRIMARY' | 'BACKUP'
  address: string
}
export interface IntegerUnattendedOpticalTarget extends IntegerUnattendedAcTarget {
  ac_id: string
  ac_address_id: string
  ac_address: string
}
const validSavedId = (id: unknown): id is string => typeof id === 'string' && id.trim() === id && validIntegerId(id)
function validAcEndpoint(target: {role: unknown; address: unknown}): boolean {
  return (target.role === 'PRIMARY' || target.role === 'BACKUP')
    && typeof target.address === 'string' && target.address.length > 0 && target.address.length <= 45
}
function usablePlanAddress(value: unknown): boolean {
  if (typeof value !== 'string' || value.length > 45) return false
  try {
    if (/^[0-9a-f:]+$/.test(value) && value.includes(':')) {
      const host = '[' + value + ']'
      return value !== '::' && !value.startsWith('ff') && new URL('http://' + host).hostname === host
    }
    if (!/^[0-9]+[.][0-9]+[.][0-9]+[.][0-9]+$/.test(value)) return false
    const first = Number(value.split('.')[0])
    return value !== '0.0.0.0' && value !== '255.255.255.255' && !(first >= 224 && first < 240)
      && new URL('http://' + value).hostname === value
  } catch {
    return false
  }
}
function validExactEndpoint(target: IntegerUnattendedAcTarget): boolean {
  return !!target && validSavedId(target.device_id) && validSavedId(target.address_id)
    && validAcEndpoint(target) && usablePlanAddress(target.address)
}
export function validIntegerUnattendedMrRadioTargets(targets: IntegerUnattendedMrRadioTarget[]): boolean {
  return Array.isArray(targets) && targets.length <= 1
    && targets.every(row => validExactEndpoint(row) && Object.keys(row).length === 5 && (row.radio === 1 || row.radio === 2 || row.radio === 3))
}
export function validIntegerUnattendedAcMeshTargets(targets: IntegerUnattendedAcTarget[]): boolean {
  return Array.isArray(targets) && targets.length <= 2
    && targets.every(row => validExactEndpoint(row) && Object.keys(row).length === 4)
    && new Set(targets.map(row => row.device_id)).size === targets.length
}
export function validIntegerUnattendedOpticalTargets(targets: IntegerUnattendedOpticalTarget[]): boolean {
  if (!Array.isArray(targets) || targets.length > 32) return false
  const aps = new Set<string>()
  const controllers = new Map<string, string>()
  for (const row of targets) {
    if (!validExactEndpoint(row) || Object.keys(row).length !== 7 || !validSavedId(row.ac_id)
      || !validSavedId(row.ac_address_id) || !usablePlanAddress(row.ac_address)
      || row.device_id === row.ac_id || row.address_id === row.ac_address_id || aps.has(row.device_id)
      || row.role !== targets[0]?.role) return false
    const endpoint = row.ac_address_id + '/' + row.ac_address
    if (controllers.has(row.ac_id) && controllers.get(row.ac_id) !== endpoint) return false
    controllers.set(row.ac_id, endpoint)
    aps.add(row.device_id)
  }
  return true
}
function validRequiredCycle(required: boolean, mesh: boolean, period: number | null | undefined): boolean {
  return !required || (typeof period === 'number' && period >= (mesh ? 5 : 1))
}
export interface IntegerUnattendedSwitchTarget {
  operation: 'SWITCH_LLDP' | 'SWITCH_PORT_INVENTORY'
  device_id: string
  address_id: string
}
export type IntegerReviewedSwitchTarget = IntegerUnattendedSwitchTarget & Pick<IntegerUnattendedAcTarget, 'role' | 'address'>
function validSwitchTargets(targets: IntegerUnattendedSwitchTarget[], requireReviewed = false): boolean {
  if (!Array.isArray(targets) || targets.length > 4) return false
  const reviewed = requireReviewed || targets.some(target => target && typeof target === 'object' && ('role' in target || 'address' in target))
  const addresses = new Map<string, string>()
  const operations = new Set<string>()
  const exactId = (value: unknown) => typeof value === 'string' && value.trim() === value && validIntegerId(value)
  for (const target of targets) {
    if (!target || Object.keys(target).length !== (reviewed ? 5 : 3) || !exactId(target.device_id) || !exactId(target.address_id)
      || (target.operation !== 'SWITCH_LLDP' && target.operation !== 'SWITCH_PORT_INVENTORY')) return false
    const endpoint = target as IntegerReviewedSwitchTarget
    if (reviewed && !validAcEndpoint(endpoint)) return false
    const address = reviewed ? [target.address_id, endpoint.role, endpoint.address].join('/') : target.address_id
    const selectedAddress = addresses.get(target.device_id)
    const operationKey = target.device_id + '/' + target.operation
    if ((selectedAddress !== undefined && selectedAddress !== address) || operations.has(operationKey)) return false
    addresses.set(target.device_id, address)
    operations.add(operationKey)
  }
  return addresses.size <= 2
}
export interface IntegerUnattendedSelection {
  quick_ping_targets: Array<{ device_id: string; address_id: string }>
  mr_mesh_targets?: Array<{device_id:string;address_id:string}>
  ac_resource_targets?: IntegerUnattendedAcTarget[]
  switch_targets?: Array<IntegerUnattendedSwitchTarget | IntegerReviewedSwitchTarget>
  fit_ap_optical_targets?: IntegerUnattendedOpticalTarget[]
  ac_mesh_targets?: IntegerUnattendedAcTarget[]
  mr_radio_targets?: IntegerUnattendedMrRadioTarget[]
  heartbeat_target?: { device_id: string; address_id: string } | null
  heartbeat_targets?: Array<{device_id:string;address_id:string}>
  syslog: boolean
  syslog_revision: string | null
  period_seconds?: number
}
export interface IntegerUnattendedStartResult extends IntegerUnattendedStatus {
  start_results: Array<{
    owner: 'quick_ping' | 'heartbeat' | 'syslog' | 'mr_mesh_link' | 'ac_fit_ap_resources' | 'switch_collection' | 'fit_ap_optical' | 'ac_mesh_link' | 'mr_radio_statistics' | 'resident_plan'
    status: 'ACCEPTED' | 'PARTIAL' | 'CANCELLED' | 'NOT_STARTED' | 'UNCONFIRMED' | 'QUEUED' | 'RETAINED' | 'RETAINED_PARTIAL'
  }>
}
export async function startIntegerUnattended(scope: IntegerUnattendedScope, selection: IntegerUnattendedSelection, signal?: AbortSignal) {
  const targetValid = (target: {device_id:string;address_id:string}) => validIntegerId(target.device_id) && validIntegerId(target.address_id)
  const targets = selection.quick_ping_targets
  const meshTargets=selection.mr_mesh_targets??[]
  const acTargets=selection.ac_resource_targets??[]
  const switchTargets=selection.switch_targets === undefined ? [] : selection.switch_targets
  const opticalTargets = selection.fit_ap_optical_targets === undefined ? [] : selection.fit_ap_optical_targets
  const acMeshTargets = selection.ac_mesh_targets === undefined ? [] : selection.ac_mesh_targets
  const mrRadioTargets = selection.mr_radio_targets === undefined ? [] : selection.mr_radio_targets
  const heartbeatTargets = selection.heartbeat_targets ?? (selection.heartbeat_target ? [selection.heartbeat_target] : [])
  const finiteTargets = targets.length + heartbeatTargets.length + meshTargets.length + acTargets.length
    + mrRadioTargets.length
    + [switchTargets, opticalTargets, acMeshTargets].reduce((count, rows) => count + (Array.isArray(rows) ? rows.length : 0), 0)
  if (targets.length > 64 || targets.some(target => !targetValid(target))
    || new Set(targets.map(target => target.device_id+'/'+target.address_id)).size !== targets.length
    || (selection.heartbeat_target === undefined) === (selection.heartbeat_targets === undefined)
    || heartbeatTargets.length>64 || heartbeatTargets.some(target=>!targetValid(target))
    || new Set(heartbeatTargets.map(target=>target.device_id+'/'+target.address_id)).size!==heartbeatTargets.length
    ||meshTargets.length>2||meshTargets.some(target=>!targetValid(target))||new Set(meshTargets.map(target=>target.device_id)).size!==meshTargets.length
    || acTargets.length>64 || new Set(acTargets.map(target=>target.device_id)).size!==acTargets.length
    || acTargets.some(target=>!targetValid(target) || !validAcEndpoint(target))
    || !validSwitchTargets(switchTargets)
    || !validIntegerUnattendedOpticalTargets(opticalTargets) || !validIntegerUnattendedAcMeshTargets(acMeshTargets)
    || !validIntegerUnattendedMrRadioTargets(mrRadioTargets)
    || (mrRadioTargets.length > 0 && (finiteTargets !== mrRadioTargets.length || selection.syslog || selection.period_seconds === undefined || selection.period_seconds < 5))
    || !validRequiredCycle(!!(opticalTargets.length || acMeshTargets.length || meshTargets.length || mrRadioTargets.length),
      !!(acMeshTargets.length || meshTargets.length || mrRadioTargets.length), selection.period_seconds)
    || (selection.syslog ? !selection.syslog_revision || !/^[a-f0-9]{64}$/.test(selection.syslog_revision) : selection.syslog_revision !== null)
    || (selection.period_seconds !== undefined && (!Number.isInteger(selection.period_seconds) || selection.period_seconds < 1
      || selection.period_seconds > 3600 || !finiteTargets))
    || ((acTargets.length || switchTargets.length || opticalTargets.length || acMeshTargets.length)
      && (selection.period_seconds === undefined || !!selection.heartbeat_target))
    || (!finiteTargets && !selection.syslog)) throw new Error('请选择有效的无人值守业务及管理地址')
  const result = await apiRequest<IntegerUnattendedStartResult>(scopePath(scope, 'start'), {method:'POST', body:JSON.stringify(selection), signal, coalesce:false})
  validate(scope, result)
  const expected = new Set([...(targets.length ? ['quick_ping'] : []), ...(heartbeatTargets.length ? ['heartbeat'] : []),
    ...(meshTargets.length ? ['mr_mesh_link'] : []), ...(acTargets.length ? ['ac_fit_ap_resources'] : []),
    ...(switchTargets.length ? ['switch_collection'] : []), ...(selection.syslog ? ['syslog'] : []),
    ...(opticalTargets.length ? ['fit_ap_optical'] : []), ...(acMeshTargets.length ? ['ac_mesh_link'] : []),
    ...(mrRadioTargets.length ? ['mr_radio_statistics'] : [])])
  const results = result.start_results
  const resident = Array.isArray(results) && results.find(item => item.owner === 'resident_plan')
  if (resident && resident.status === 'UNCONFIRMED') expected.add('resident_plan')
  if (!Array.isArray(results) || results.length !== expected.size ||
      results.some(item => !expected.delete(item.owner) || (!['ACCEPTED','PARTIAL','CANCELLED','NOT_STARTED','UNCONFIRMED','QUEUED'].includes(item.status) && !(item.owner==='syslog'&&['RETAINED','RETAINED_PARTIAL'].includes(item.status)))) || expected.size)
    throw new Error('无人值守各业务启动结果未确认')
  return result
}

export interface IntegerUnattendedLiveTarget {
  kind: 'QUICK_PING' | 'HEARTBEAT'
  device_id: IntegerWireId
  address_id: IntegerWireId
  role: 'PRIMARY' | 'BACKUP'
  address: string
}
export interface IntegerLiveBucket {
  start_ms: number
  observed: number
  lost: number
  mean_rtt_ms: number | null
  loss_percent: number | null
}
export interface IntegerLiveLossEvent {
  first_ms: number
  last_loss_ms: number
  recovered_ms: number | null
  lost: number
}
export interface IntegerUnattendedLiveSummary extends IntegerUnattendedLiveTarget {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  coverage: 'COMMITTED_LOCAL_SOURCE_FACTS_ONLY'
  start_ms: number
  end_ms: number
  bucket_ms: 5000
  buckets: IntegerLiveBucket[]
  observed: number
  lost: number
  event_total: number
  event_page: number
  events: IntegerLiveLossEvent[]
  more_events: boolean
}
export const liveTargetKey=(target:IntegerUnattendedLiveTarget)=>[target.kind,String(target.device_id),String(target.address_id)].join('/')
function validLiveTarget(target:IntegerUnattendedLiveTarget) {
  return !!target && ['QUICK_PING','HEARTBEAT'].includes(target.kind) && integerQuickPingIdText(target.device_id)!==null
    && integerQuickPingIdText(target.address_id)!==null && ['PRIMARY','BACKUP'].includes(target.role)
    && typeof target.address==='string' && target.address.length>0 && target.address.length<=64
}
export async function getIntegerUnattendedLiveSummary(scope:IntegerUnattendedScope,target:IntegerUnattendedLiveTarget,
    windowSeconds:number,eventPage=1,anchorEndMs?:number,signal?:AbortSignal) {
  if (!validLiveTarget(target) || ![60,180,300,600].includes(windowSeconds)
    || !Number.isSafeInteger(eventPage) || eventPage<1 || eventPage>32
    || (anchorEndMs!==undefined && (!Number.isSafeInteger(anchorEndMs)||anchorEndMs%5000!==0))) throw new Error('实时趋势范围无效')
  const base=scopePath(scope,'live-summary')
  const query=new URLSearchParams({kind:target.kind,device_id:String(target.device_id),address_id:String(target.address_id),
    window_seconds:String(windowSeconds),event_page:String(eventPage)})
  if(anchorEndMs!==undefined)query.set('anchor_end_ms',String(anchorEndMs))
  const result=await apiRequest<IntegerUnattendedLiveSummary>(base+'&'+query,{signal,coalesce:false})
  const count=(value:number)=>Number.isSafeInteger(value)&&value>=0&&value<=2048
  const scalar=(value:number|null,max:number)=>typeof value==='number'&&Number.isFinite(value)&&value>=0&&value<=max
  if (!result || result.model!=='netconsole-v2-integer' || result.schema_version!==1 || String(result.site_id)!==String(scope.siteId)
    || result.launch_id!==scope.launchId || !validLiveTarget(result) || liveTargetKey(result)!==liveTargetKey(target)
    || result.role!==target.role || result.address!==target.address || result.coverage!=='COMMITTED_LOCAL_SOURCE_FACTS_ONLY'
    || result.bucket_ms!==5000 || !Number.isSafeInteger(result.start_ms)||!Number.isSafeInteger(result.end_ms)
    || result.end_ms%5000!==0 || result.end_ms-result.start_ms!==windowSeconds*1000 || (anchorEndMs!==undefined&&result.end_ms!==anchorEndMs)
    || !count(result.observed)||!count(result.lost)||result.lost>result.observed
    || !Array.isArray(result.buckets)||result.buckets.length!==windowSeconds/5
    || result.buckets.some((item,index)=>!item||item.start_ms!==result.start_ms+index*5000
      || !count(item.observed)||!count(item.lost)||item.lost>item.observed
      || (item.observed===0 ? item.loss_percent!==null : !scalar(item.loss_percent,100)||Math.abs(item.loss_percent!-100*item.lost/item.observed)>.001)
      || (item.observed===item.lost ? item.mean_rtt_ms!==null : !scalar(item.mean_rtt_ms,60000)))
    || result.buckets.reduce((sum,row)=>sum+row.observed,0)!==result.observed
    || result.buckets.reduce((sum,row)=>sum+row.lost,0)!==result.lost
    || !count(result.event_total)||result.event_total>result.lost||result.event_page!==eventPage
    || !Array.isArray(result.events)||result.events.length!==Math.max(0,Math.min(64,result.event_total-(eventPage-1)*64))
    || result.events.some(item=>!item||!Number.isSafeInteger(item.first_ms)||!Number.isSafeInteger(item.last_loss_ms)
      || item.first_ms<result.start_ms||item.last_loss_ms<item.first_ms||item.last_loss_ms>=result.end_ms
      || !count(item.lost)||item.lost<1
      || (item.recovered_ms!==null&&(!Number.isSafeInteger(item.recovered_ms)||item.recovered_ms<item.last_loss_ms||item.recovered_ms>=result.end_ms)))
    || result.more_events!==(eventPage*64<result.event_total)) throw new Error('实时趋势数据未确认')
  return result
}


type SavedPlanTarget={device_id:string;address_id:string}
export interface IntegerSavedUnattendedPlan {
  quick_ping_targets:SavedPlanTarget[]
  heartbeat_targets:SavedPlanTarget[]
  mr_mesh_targets?:SavedPlanTarget[]
  ac_resource_targets?:IntegerUnattendedAcTarget[]
  switch_targets?:IntegerReviewedSwitchTarget[]
  fit_ap_optical_targets?: IntegerUnattendedOpticalTarget[]
  ac_mesh_targets?: IntegerUnattendedAcTarget[]
  mr_radio_targets?: IntegerUnattendedMrRadioTarget[]
  syslog:boolean
  period_seconds:number|null
}
export interface IntegerSavedPlanReviewedTarget {
  device_id:IntegerWireId
  address_id:IntegerWireId
  state:'READY'|'UNAVAILABLE'
  device_name:string|null
  role:'PRIMARY'|'BACKUP'|null
  address:string|null
  reason:string|null
}
type IntegerSavedPlanReviewedOpticalTarget = IntegerUnattendedOpticalTarget
  & Pick<IntegerSavedPlanReviewedTarget, 'state' | 'device_name' | 'reason'> & { ac_name: string | null }
const RESIDENT_PLAN_STATES = ['ABSENT', 'READY', 'STOPPED', 'PAUSED', 'STARTING', 'ACTIVE', 'PAUSE_PENDING', 'STOP_PENDING', 'BLOCKED'] as const
export type ResidentPlanAction = 'pause' | 'resume' | 'delete'

interface ResidentPlanExecutionTiming {
  last_execution_time_ns: string | null
  last_execution_round: number | null
  next_eligible_time_ns: string | null
}

type ResidentPlanExecutionMember = ResidentPlanExecutionTiming & { last: { outcome: string } | null } & (
  { owner: 'mr_mesh_link' | 'ac_mesh_link'; target: IntegerUnattendedAcTarget }
  | { owner: 'mr_radio_statistics'; target: IntegerUnattendedMrRadioTarget }
)

interface ResidentPlanExecutionSummary extends ResidentPlanExecutionTiming {
  last_execution_results: Array<{ owner: typeof ROUND_RESULT_OWNERS[number]; status: string }>
  members: ResidentPlanExecutionMember[]
}

export interface ResidentPlanManagement {
  state: typeof RESIDENT_PLAN_STATES[number]
  action_token: string | null
  plan_generation: string | null
  can_pause: boolean
  can_resume: boolean
  can_delete: boolean
  execution?: ResidentPlanExecutionSummary | null
}

function validResidentPlanToken(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0 && value.length <= 512 && value === value.trim()
}

function validResidentExecutionTiming(value: ResidentPlanExecutionTiming): boolean {
  return residentOptionalIdentity(value.last_execution_time_ns) && residentRound(value.last_execution_round)
    && residentOptionalIdentity(value.next_eligible_time_ns)
}

function validResidentExecutionSummary(value: ResidentPlanExecutionSummary): boolean {
  return !!value && validResidentExecutionTiming(value) && Array.isArray(value.last_execution_results)
    && value.last_execution_results.every(result => !!result && ROUND_RESULT_OWNERS.includes(result.owner) && residentStatus(result.status))
    && Array.isArray(value.members) && value.members.every(member => !!member
      && (member.owner === 'mr_radio_statistics' ? validIntegerUnattendedMrRadioTargets([member.target])
        : (member.owner === 'mr_mesh_link' || member.owner === 'ac_mesh_link') && validExactEndpoint(member.target))
      && validResidentExecutionTiming(member) && (member.last === null || (!!member.last && residentStatus(member.last.outcome))))
}

function validResidentPlanManagement(value: ResidentPlanManagement, hasPlan: boolean): boolean {
  return !!value && RESIDENT_PLAN_STATES.includes(value.state)
    && (hasPlan ? value.state !== 'ABSENT' : value.state === 'ABSENT' || value.state === 'BLOCKED')
    && (value.plan_generation === null || (typeof value.plan_generation === 'string' && validIntegerId(value.plan_generation)))
    && [value.can_pause, value.can_resume, value.can_delete].every(flag => typeof flag === 'boolean')
    && (value.execution == null || validResidentExecutionSummary(value.execution))
    && (!(value.can_resume || value.can_delete) || ['READY', 'STOPPED', 'PAUSED'].includes(value.state))
    && (value.action_token === null || validResidentPlanToken(value.action_token))
    && (!(value.can_pause || value.can_resume || value.can_delete) || (hasPlan && validResidentPlanToken(value.action_token)))
}

export interface IntegerSavedUnattendedPlanResponse {
  model:'netconsole-v2-integer';schema_version:1;site_id:IntegerWireId;launch_id:string
  management?: ResidentPlanManagement
  schema_ready:boolean
  revision:string|null
  plan:null|{
    quick_ping_targets:IntegerSavedPlanReviewedTarget[]
    heartbeat_targets:IntegerSavedPlanReviewedTarget[]
    mr_mesh_targets?:IntegerSavedPlanReviewedTarget[]
    ac_resource_targets?:Array<IntegerSavedPlanReviewedTarget & Pick<IntegerUnattendedAcTarget, 'role' | 'address'>>
    switch_targets?:Array<IntegerSavedPlanReviewedTarget & Pick<IntegerReviewedSwitchTarget, 'operation' | 'role' | 'address'>>
    fit_ap_optical_targets?: IntegerSavedPlanReviewedOpticalTarget[]
    ac_mesh_targets?: Array<IntegerSavedPlanReviewedTarget & Pick<IntegerUnattendedAcTarget, 'role' | 'address'>>
    mr_radio_targets?: Array<IntegerSavedPlanReviewedTarget & Pick<IntegerUnattendedMrRadioTarget, 'role' | 'address' | 'radio'>>
    syslog:boolean
    period_seconds:number|null
  }
}
const validPlanRevision=(revision:unknown):revision is string=>typeof revision==='string'&&/^[a-f0-9]{64}$/.test(revision)&&revision.length===64
function validSavedOptions(plan: IntegerSavedUnattendedPlan | NonNullable<IntegerSavedUnattendedPlanResponse['plan']>): boolean {
  const mesh = plan.mr_mesh_targets?.length ?? 0
  const ac = plan.ac_resource_targets?.length ?? 0
  const switches = plan.switch_targets?.length ?? 0
  const optical = plan.fit_ap_optical_targets?.length ?? 0
  const acMesh = plan.ac_mesh_targets?.length ?? 0
  const mrRadio = plan.mr_radio_targets?.length ?? 0
  const ordinary = plan.quick_ping_targets.length + plan.heartbeat_targets.length + mesh + ac + switches
  const finite = ordinary + optical + acMesh + mrRadio
  const { syslog, period_seconds: period } = plan
  return typeof syslog==='boolean'&&(finite>0||syslog)
    && (!mrRadio || (!ordinary && !optical && !acMesh && !syslog))
    &&(period===null || typeof period==='number'&&Number.isInteger(period)&&period>=1&&period<=3600&&finite>0)
    &&validRequiredCycle(!!(ac || switches || mesh || optical || acMesh || mrRadio), !!(mesh || acMesh || mrRadio), period)
}
function validateSavedUnattendedPlan(scope:IntegerUnattendedScope,value:IntegerSavedUnattendedPlanResponse) {
  if(!value||value.model!=='netconsole-v2-integer'||value.schema_version!==1
    ||integerQuickPingIdText(value.site_id)!==String(scope.siteId)||value.launch_id!==scope.launchId
    ||typeof value.schema_ready!=='boolean'||(!value.schema_ready&&value.plan!==null)
    ||(value.plan===null?value.revision!==null:!validPlanRevision(value.revision)))throw new Error('已保存采集方案范围未确认')
  if (value.management !== undefined && !validResidentPlanManagement(value.management, value.plan !== null))
    throw new Error('常驻计划管理身份未确认')
  if(value.plan===null)return value
  const compactId = (id: unknown) => integerQuickPingIdText(id) !== null
  const validReview=(row:IntegerSavedPlanReviewedTarget, frozenEndpoint=false, validId = compactId)=>!!row&&validId(row.device_id)&&validId(row.address_id)
      &&(row.device_name===null||typeof row.device_name==='string'&&row.device_name.length>0&&row.device_name.length<=255)
      &&(row.state==='READY'?!!row.device_name&&validAcEndpoint(row)&&row.reason===null
        :row.state==='UNAVAILABLE'&&typeof row.reason==='string'&&row.reason.length>0&&row.reason.length<=128
          &&(frozenEndpoint ? validAcEndpoint(row) : row.reason === 'ADDRESS_CLOSED'
            ? validAcEndpoint(row) && usablePlanAddress(row.address)
            : row.address === null && row.role === null))
  const validReviewRows=(rows:IntegerSavedPlanReviewedTarget[], frozenEndpoint=false)=>Array.isArray(rows)&&rows.length<=64
    &&rows.every(row=>validReview(row,frozenEndpoint))
    &&new Set(rows.map(row=>frozenEndpoint ? String(row.device_id) : String(row.device_id)+'/'+String(row.address_id))).size===rows.length
  const plan=value.plan
  const meshTargets=plan?.mr_mesh_targets??[]
  const acTargets=plan?.ac_resource_targets??[]
  const switchTargets=plan?.switch_targets === undefined ? [] : plan.switch_targets
  const opticalTargets = plan?.fit_ap_optical_targets === undefined ? [] : plan.fit_ap_optical_targets
  const acMeshTargets = plan?.ac_mesh_targets === undefined ? [] : plan.ac_mesh_targets
  const mrRadioTargets = plan?.mr_radio_targets === undefined ? [] : plan.mr_radio_targets
  if(!plan||!validReviewRows(plan.quick_ping_targets)||!validReviewRows(plan.heartbeat_targets)||!validReviewRows(meshTargets)||!validReviewRows(acTargets,true)
    ||!Array.isArray(switchTargets)||!switchTargets.every(row=>validReview(row,true))
    ||!validSwitchTargets(switchTargets.map(row=>({operation:row.operation,device_id:String(row.device_id),address_id:String(row.address_id),role:row.role,address:row.address})),true)
    ||!Array.isArray(opticalTargets)||!opticalTargets.every(row=>validReview(row,true,validSavedId)
      && (row.state === 'UNAVAILABLE' && row.ac_name === null || typeof row.ac_name === 'string'
        && row.ac_name.length > 0 && row.ac_name.length <= 255))
    ||!validIntegerUnattendedOpticalTargets(opticalTargets.map(({device_id,address_id,role,address,ac_id,ac_address_id,ac_address}) =>
      ({device_id,address_id,role,address,ac_id,ac_address_id,ac_address})))
    ||!validReviewRows(acMeshTargets,true)||!validIntegerUnattendedAcMeshTargets(acMeshTargets.map(row => ({
      device_id:String(row.device_id),address_id:String(row.address_id),role:row.role,address:row.address,
    })))
    ||!validReviewRows(mrRadioTargets,true)||!validIntegerUnattendedMrRadioTargets(mrRadioTargets.map(row => ({
      device_id:String(row.device_id),address_id:String(row.address_id),role:row.role,address:row.address,radio:row.radio,
    })))
    ||meshTargets.length>2||new Set(meshTargets.map(row=>String(row.device_id))).size!==meshTargets.length
    ||!validSavedOptions(plan))
    throw new Error('已保存采集方案内容未确认')
  return value
}
export async function getIntegerSavedUnattendedPlan(scope:IntegerUnattendedScope,signal?:AbortSignal){
  return validateSavedUnattendedPlan(scope,await apiRequest<IntegerSavedUnattendedPlanResponse>(scopePath(scope,'plan'),{signal,coalesce:false}))
}

export function matchesIntegerSavedUnattendedPlan(saved: IntegerSavedUnattendedPlanResponse['plan'], plan: IntegerSavedUnattendedPlan): boolean {
  const idsMatch = (actual: IntegerSavedPlanReviewedTarget[] = [], expected: SavedPlanTarget[] = []) =>
    actual.length === expected.length && actual.every((row, i) =>
      row.state === 'READY' && String(row.device_id) === expected[i]?.device_id && String(row.address_id) === expected[i]?.address_id)
  const endpointMatch = (row: Pick<IntegerSavedPlanReviewedTarget, 'role' | 'address'>, endpoint?: IntegerUnattendedAcTarget) =>
    !!endpoint && row.role === endpoint.role && row.address === endpoint.address
  return !!saved && saved.syslog === plan.syslog && saved.period_seconds === plan.period_seconds
    && idsMatch(saved.quick_ping_targets, plan.quick_ping_targets)
    && idsMatch(saved.heartbeat_targets, plan.heartbeat_targets)
    && idsMatch(saved.mr_mesh_targets, plan.mr_mesh_targets)
    && idsMatch(saved.ac_resource_targets, plan.ac_resource_targets)
    && idsMatch(saved.switch_targets, plan.switch_targets)
    && idsMatch(saved.fit_ap_optical_targets, plan.fit_ap_optical_targets)
    && idsMatch(saved.ac_mesh_targets, plan.ac_mesh_targets)
    && idsMatch(saved.mr_radio_targets, plan.mr_radio_targets)
    && (saved.ac_resource_targets ?? []).every((row, i) => endpointMatch(row, plan.ac_resource_targets?.[i]))
    && (saved.switch_targets ?? []).every((row, i) => {
      const target = plan.switch_targets?.[i]
      return row.operation === target?.operation && endpointMatch(row, target)
    })
    && (saved.fit_ap_optical_targets ?? []).every((row, i) => {
      const target = plan.fit_ap_optical_targets?.[i]
      return !!target && endpointMatch(row, target) && row.ac_id === target.ac_id
        && row.ac_address_id === target.ac_address_id && row.ac_address === target.ac_address
    })
    && (saved.ac_mesh_targets ?? []).every((row, i) => endpointMatch(row, plan.ac_mesh_targets?.[i]))
    && (saved.mr_radio_targets ?? []).every((row, i) => endpointMatch(row, plan.mr_radio_targets?.[i]) && row.radio === plan.mr_radio_targets?.[i]?.radio)
}

export async function saveIntegerUnattendedPlan(scope:IntegerUnattendedScope,plan:IntegerSavedUnattendedPlan,
  expectedRevision:string|null,syslogRevision:string|null,signal?:AbortSignal){
  const normalizedPlan={...plan,mr_mesh_targets:plan.mr_mesh_targets??[],ac_resource_targets:plan.ac_resource_targets??[],
    switch_targets:plan.switch_targets === undefined ? [] : plan.switch_targets,
    fit_ap_optical_targets:plan.fit_ap_optical_targets === undefined ? [] : plan.fit_ap_optical_targets,
    ac_mesh_targets:plan.ac_mesh_targets === undefined ? [] : plan.ac_mesh_targets,
    mr_radio_targets:plan.mr_radio_targets === undefined ? [] : plan.mr_radio_targets}
  const targetsValid=(rows:SavedPlanTarget[])=>Array.isArray(rows)&&rows.length<=64
    &&rows.every(row=>!!row&&Object.keys(row).length===2&&validSavedId(row.device_id)&&validSavedId(row.address_id))
    &&new Set(rows.map(row=>row.device_id+'/'+row.address_id)).size===rows.length
  if(!targetsValid(normalizedPlan.quick_ping_targets)||!targetsValid(normalizedPlan.heartbeat_targets)||!targetsValid(normalizedPlan.mr_mesh_targets)
    ||normalizedPlan.mr_mesh_targets.length>2||new Set(normalizedPlan.mr_mesh_targets.map(row=>row.device_id)).size!==normalizedPlan.mr_mesh_targets.length
    ||!Array.isArray(normalizedPlan.ac_resource_targets)||normalizedPlan.ac_resource_targets.length>64
    ||normalizedPlan.ac_resource_targets.some(row=>!row||Object.keys(row).length!==4||!validSavedId(row.device_id)||!validSavedId(row.address_id)||!validAcEndpoint(row))
    ||new Set(normalizedPlan.ac_resource_targets.map(row=>row.device_id)).size!==normalizedPlan.ac_resource_targets.length
    ||!validSwitchTargets(normalizedPlan.switch_targets,true)
    ||!validIntegerUnattendedOpticalTargets(normalizedPlan.fit_ap_optical_targets)
    ||!validIntegerUnattendedAcMeshTargets(normalizedPlan.ac_mesh_targets)
    ||!validIntegerUnattendedMrRadioTargets(normalizedPlan.mr_radio_targets)
    ||!validSavedOptions(normalizedPlan)
    ||!(expectedRevision===null||validPlanRevision(expectedRevision))
    ||(plan.syslog?!validPlanRevision(syslogRevision):syslogRevision!==null))throw new Error('请选择有效的采集方案')
  const result=validateSavedUnattendedPlan(scope,await apiRequest<IntegerSavedUnattendedPlanResponse>(scopePath(scope,'plan'),{
    method:'PUT',body:JSON.stringify({plan,expected_revision:expectedRevision,syslog_revision:syslogRevision}),signal,coalesce:false,
  }))
  if (!result.schema_ready || !matchesIntegerSavedUnattendedPlan(result.plan, plan)) throw new Error('采集方案保存回读未确认')
  return result
}

export async function changeIntegerResidentPlan(
  scope: IntegerUnattendedScope, action: ResidentPlanAction, snapshot: IntegerSavedUnattendedPlanResponse,
  syslogRevision: string | null, signal: AbortSignal,
): Promise<IntegerSavedUnattendedPlanResponse> {
  validateSavedUnattendedPlan(scope, snapshot)
  const management = snapshot.management
  const plan = snapshot.plan
  const actionKey = ('can_' + action) as 'can_pause' | 'can_resume' | 'can_delete'
  if (!plan || !validPlanRevision(snapshot.revision) || !management?.[actionKey]
    || !validResidentPlanToken(management.action_token)
    || (action === 'resume' && plan.syslog ? !validPlanRevision(syslogRevision) : syslogRevision !== null)) {
    throw new Error('常驻计划身份或操作条件已变化，请刷新')
  }
  const body = { expected_revision: snapshot.revision, action_token: management.action_token }
  const result = await apiRequest<IntegerSavedUnattendedPlanResponse>(
    scopePath(scope, action === 'delete' ? 'plan' : action === 'pause' ? 'plan/pause' : 'plan/resume'), {
      method: action === 'delete' ? 'DELETE' : 'POST',
      body: JSON.stringify(action === 'resume' ? { ...body, syslog_revision: syslogRevision } : body),
      signal, coalesce: false,
    },
  )
  signal.throwIfAborted()
  validateSavedUnattendedPlan(scope, result)
  if (!result.management || (action === 'delete' ? result.plan !== null : result.revision !== snapshot.revision)) {
    throw new Error('常驻计划操作结果未确认')
  }
  return result
}

export interface ResidentPlanExecutionTask {
  task_id: string
  session_id: string
  run_id: string | null
  operation: string
  state: string
  outcome: string | null
  started_at_ns: string | null
  completed_at_ns: string | null
  failure_reason: string | null
  history: { fact_count: number | null; raw_receipt_sha256: string | null } | null
}

export interface ResidentPlanExecution {
  execution_key: string
  plan_generation: string
  activation_sequence: string
  origin_launch_id: string
  source: string
  round_number: number | null
  run_id: string | null
  parent_task_id: string | null
  state: string
  started_at_ns: string | null
  completed_at_ns: string | null
  failure_reason: string | null
  tasks: ResidentPlanExecutionTask[]
}

interface ResidentPlanExecutionPage {
  site_id: IntegerWireId
  launch_id: string
  plan_generation: string | null
  items: ResidentPlanExecution[]
  next_cursor: string | null
  unindexed_sources: string[]
  latest_completed?: ResidentPlanExecution | null
}

const residentCompletionStates = new Set(['COMPLETED', 'PARTIAL', 'FAILED', 'CANCELLED'])
const residentIdentity = (value: unknown): value is string => typeof value === 'string' && validIntegerId(value)
const residentOptionalIdentity = (value: unknown) => value === null || residentIdentity(value)
const residentRunIdentity = (value: unknown) => value === null || (typeof value === 'string'
  && (validIntegerId(value) || /^[a-f0-9]{32}$/.test(value)))
const residentRound = (value: number | null) => value === null || Number.isSafeInteger(value) && value > 0
const residentStatus = (value: unknown) => typeof value === 'string' && value.length > 0 && value.length <= 128
const residentOptionalStatus = (value: unknown) => value === null || residentStatus(value)
const residentCursor = (value: unknown): value is string => typeof value === 'string'
  && value.length > 0 && value.length <= 2048 && value === value.trim()

function validResidentExecutionTask(task: ResidentPlanExecutionTask): boolean {
  return !!task && residentIdentity(task.task_id) && residentIdentity(task.session_id)
    && residentRunIdentity(task.run_id) && residentStatus(task.operation) && residentStatus(task.state)
    && residentOptionalStatus(task.outcome) && residentOptionalStatus(task.failure_reason)
    && residentOptionalIdentity(task.started_at_ns) && residentOptionalIdentity(task.completed_at_ns)
    && (task.history === null || (!!task.history
      && (task.history.fact_count === null || Number.isSafeInteger(task.history.fact_count) && task.history.fact_count >= 0)
      && (task.history.raw_receipt_sha256 === null || validPlanRevision(task.history.raw_receipt_sha256))))
}

function validResidentExecution(item: ResidentPlanExecution, planGeneration: string | null): boolean {
  return !!item && residentCursor(item.execution_key) && residentIdentity(item.plan_generation) && (planGeneration === null || item.plan_generation === planGeneration)
    && residentIdentity(item.activation_sequence) && typeof item.origin_launch_id === 'string'
    && item.origin_launch_id.length === 32 && /^[a-f0-9]{32}$/.test(item.origin_launch_id)
    && residentStatus(item.source) && residentRound(item.round_number) && residentRunIdentity(item.run_id)
    && residentOptionalIdentity(item.parent_task_id) && residentStatus(item.state)
    && residentOptionalStatus(item.failure_reason) && residentOptionalIdentity(item.started_at_ns)
    && residentOptionalIdentity(item.completed_at_ns) && Array.isArray(item.tasks) && item.tasks.every(validResidentExecutionTask)
    && new Set(item.tasks.map(task => task.task_id)).size === item.tasks.length
}

export async function getIntegerResidentPlanExecutions(
  scope: IntegerUnattendedScope,
  options: { planGeneration: string | null; cursor: string | null; includeLatest?: boolean; signal: AbortSignal },
): Promise<ResidentPlanExecutionPage> {
  const { planGeneration, cursor, includeLatest = false, signal } = options
  if (!residentOptionalIdentity(planGeneration) || (cursor !== null && (!residentCursor(cursor) || includeLatest))) {
    throw new Error('常驻计划历史范围未确认')
  }
  const limit = 20
  const params = new URLSearchParams({ limit: String(limit) })
  if (planGeneration !== null) params.set('plan_generation', planGeneration)
  if (cursor !== null) params.set('cursor', cursor)
  if (includeLatest) params.set('include_latest', '1')
  const page = await apiRequest<ResidentPlanExecutionPage>(scopePath(scope, 'plan/executions') + '&' + params, {
    signal, coalesce: false,
  })
  signal.throwIfAborted()
  if (!page || (residentIdentity(page.site_id) ? page.site_id : integerQuickPingIdText(page.site_id)) !== String(scope.siteId)
    || page.launch_id !== scope.launchId
    || page.plan_generation !== planGeneration || !Array.isArray(page.items) || page.items.length > limit
    || page.items.some(item => !validResidentExecution(item, planGeneration))
    || new Set(page.items.map(item => item.execution_key)).size !== page.items.length
    || (page.next_cursor !== null && (!residentCursor(page.next_cursor) || page.next_cursor === cursor))
    || !Array.isArray(page.unindexed_sources) || page.unindexed_sources.some(source => !residentStatus(source))) {
    throw new Error('常驻计划历史或执行证据未确认')
  }
  const latest = page.latest_completed
  if (Object.hasOwn(page, 'latest_completed') !== includeLatest || (latest !== null && includeLatest
    && (!latest || !validResidentExecution(latest, planGeneration) || !residentCompletionStates.has(latest.state)
      || !residentIdentity(latest.completed_at_ns)))) {
    throw new Error('常驻计划历史或执行证据未确认')
  }
  return page
}
