import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export interface IntegerUnattendedScope {
  siteId: IntegerWireId
  launchId: string
}
export const UNATTENDED_OWNERS = [
  'quick_ping', 'syslog', 'heartbeat', 'fit_ap_optical', 'switch_lldp',
  'switch_port_inventory', 'ac_fit_ap_resources', 'mr_mesh_link', 'ac_mesh_link',
] as const
export type UnattendedOwner = typeof UNATTENDED_OWNERS[number]
const OWNER_STATES = [
  'NOT_CONFIGURED', 'NOT_STARTED', 'ATTEMPTED', 'OWNED', 'QUEUED', 'BUSY', 'UNKNOWN',
  'READY', 'RUNNING', 'PARTIAL', 'STOPPED', 'UNAVAILABLE', 'COMPLETED', 'FAILED', 'DRAIN_UNCONFIRMED',
] as const
const DRAIN_STATES = ['NOT_CONFIGURED', 'NOT_PROBED', 'DRAINED', 'UNCONFIRMED', 'FINALIZATION_FAILED'] as const
const STATES = ['EMPTY', 'OPEN', 'DRAIN_PENDING', 'DRAINED', 'DRAIN_FAILED'] as const
const AVAILABILITY = ['EMPTY', 'PARTIAL', 'ALL_CONFIGURED'] as const
export interface IntegerUnattendedOwnerStatus {
  configured: boolean
  state: typeof OWNER_STATES[number]
  drain: typeof DRAIN_STATES[number]
}
export interface IntegerUnattendedStatus {
  model: 'netconsole-v2-integer'
  schema_version: 1
  site_id: IntegerWireId
  launch_id: string
  state: typeof STATES[number]
  availability: typeof AVAILABILITY[number]
  terminal_for_launch: boolean
  aggregate_start_available: false
  owners: Record<UnattendedOwner, IntegerUnattendedOwnerStatus>
}

function scopePath(scope: IntegerUnattendedScope, operation: 'status' | 'stop' | 'tasks'): string {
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
    || typeof result.terminal_for_launch !== 'boolean' || result.aggregate_start_available !== false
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
  if (result.availability !== availability || (configured === 0) !== (result.state === 'EMPTY')
    || (result.state !== 'EMPTY' && result.terminal_for_launch !== (result.state !== 'OPEN'))
    || (result.state === 'DRAINED' && UNATTENDED_OWNERS.some(name => {
      const owner = result.owners[name]
      return owner.configured && owner.drain !== 'DRAINED'
    }))
    || (result.state === 'DRAIN_FAILED' && !UNATTENDED_OWNERS.some(name => result.owners[name].drain === 'FINALIZATION_FAILED'))) {
    throw new Error('Host 返回的无人值守终止状态不一致')
  }
  return result
}

async function requestStatus(
  scope: IntegerUnattendedScope, operation: 'status' | 'stop', signal?: AbortSignal,
): Promise<IntegerUnattendedStatus> {
  return validate(scope, await apiRequest<IntegerUnattendedStatus>(scopePath(scope, operation), {
    ...(operation === 'stop' ? { method: 'POST' } : {}), signal, coalesce: false,
  }))
}

export function getIntegerUnattendedStatus(scope: IntegerUnattendedScope, signal?: AbortSignal) {
  return requestStatus(scope, 'status', signal)
}

export function stopIntegerUnattended(scope: IntegerUnattendedScope, signal?: AbortSignal) {
  return requestStatus(scope, 'stop', signal)
}

export interface IntegerUnattendedTaskEvidence {
  task_id: IntegerWireId
  session_id: IntegerWireId
  persisted_state: 'ADMITTED' | 'DISPATCH_CLAIMED' | 'COMPLETED' | 'PREPARATION_ABANDONED'
  fact_evidence: 'NOT_COMPLETED' | 'UNCONFIRMED' | 'VERIFIED'
  verified_facts: 3 | null
}
export interface IntegerUnattendedTasks extends IntegerUnattendedStatus {
  coverage: 'CURRENT_HOST_BOUND_ONLY'
  quick_ping_task: {
    status: 'NOT_BOUND' | 'NOT_AUTHORIZED' | 'BUSY' | 'UNAVAILABLE' | 'READ'
    task: IntegerUnattendedTaskEvidence | null
  }
  other_runs: Array<{
    owner: 'heartbeat' | 'syslog' | 'mr_mesh_link' | 'ac_mesh_link' | 'fit_ap_optical' | 'ac_fit_ap_resources' | 'switch_lldp' | 'switch_port_inventory'
    identity_origin: 'HOST_BOUND_RUN' | 'HOST_BOUND_SESSION'
    run_id: IntegerWireId | null
    session_id: IntegerWireId | null
    tasks_binding: 'NOT_STARTED' | 'READ' | 'UNAVAILABLE'
    tasks: Array<{
      task_id: IntegerWireId
      session_id: IntegerWireId
      operation: 'HEARTBEAT' | 'SYSLOG' | 'MR_MESH_LINK' | 'AC_MESH_LINK' | 'FIT_AP_OPTICAL' | 'AC_FIT_AP_RESOURCES' | 'SWITCH_LLDP' | 'SWITCH_PORT_INVENTORY'
      state: 'ADMITTED' | 'DISPATCH_CLAIMED' | 'RUNNING' | 'COMPLETED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED'
      outcome: 'OBSERVED' | 'RAW_ONLY' | 'FAILED' | 'CANCELLED' | 'DRAIN_UNCONFIRMED' | null
      fact_count: number | null
    }>
  }>
}

export async function getIntegerUnattendedTasks(
  scope: IntegerUnattendedScope, signal?: AbortSignal,
): Promise<IntegerUnattendedTasks> {
  const result = await apiRequest<IntegerUnattendedTasks>(scopePath(scope, 'tasks'), { signal, coalesce: false })
  validate(scope, result)
  const evidence = result.quick_ping_task
  if (result.coverage !== 'CURRENT_HOST_BOUND_ONLY' || !evidence
    || !['NOT_BOUND', 'NOT_AUTHORIZED', 'BUSY', 'UNAVAILABLE', 'READ'].includes(evidence.status)
    || (evidence.status === 'READ') !== (evidence.task !== null) || !Array.isArray(result.other_runs)
    || result.other_runs.length > 8) {
    throw new Error('Host 返回的当前任务证据无效')
  }
  const task = evidence.task
  if (task !== null && (!task || integerQuickPingIdText(task.task_id) === null
    || integerQuickPingIdText(task.session_id) === null
    || !['ADMITTED', 'DISPATCH_CLAIMED', 'COMPLETED', 'PREPARATION_ABANDONED'].includes(task.persisted_state)
    || (task.persisted_state === 'COMPLETED'
      ? !['VERIFIED', 'UNCONFIRMED'].includes(task.fact_evidence) : task.fact_evidence !== 'NOT_COMPLETED')
    || task.verified_facts !== (task.fact_evidence === 'VERIFIED' ? 3 : null))) {
    throw new Error('Host 返回的 Quick Ping 任务或 Facts 证据无效')
  }
  const owners = new Set<string>()
  for (const run of result.other_runs) {
    if (!run || !['heartbeat', 'syslog', 'mr_mesh_link', 'ac_mesh_link', 'fit_ap_optical', 'ac_fit_ap_resources', 'switch_lldp', 'switch_port_inventory'].includes(run.owner) || owners.has(run.owner)
      || !result.owners[run.owner].configured || run.identity_origin !== (['mr_mesh_link', 'ac_mesh_link', 'fit_ap_optical', 'ac_fit_ap_resources', 'switch_lldp', 'switch_port_inventory'].includes(run.owner) ? 'HOST_BOUND_SESSION' : 'HOST_BOUND_RUN')
      || !['NOT_STARTED', 'READ', 'UNAVAILABLE'].includes(run.tasks_binding)
      || !Array.isArray(run.tasks) || (run.tasks_binding !== 'READ' && run.tasks.length !== 0)
      || (['mr_mesh_link', 'ac_mesh_link', 'fit_ap_optical', 'ac_fit_ap_resources', 'switch_lldp', 'switch_port_inventory'].includes(run.owner) ? run.run_id !== null || run.tasks.length !== (run.tasks_binding === 'READ' ? 1 : 0) : integerQuickPingIdText(run.run_id) === null)
      || (run.owner === 'heartbeat' ? run.session_id !== null : integerQuickPingIdText(run.session_id) === null)
      || run.tasks.some(task => integerQuickPingIdText(task.task_id) === null
        || integerQuickPingIdText(task.session_id) === null
        || task.operation !== ({ heartbeat: 'HEARTBEAT', syslog: 'SYSLOG', mr_mesh_link: 'MR_MESH_LINK', ac_mesh_link: 'AC_MESH_LINK', fit_ap_optical: 'FIT_AP_OPTICAL', ac_fit_ap_resources: 'AC_FIT_AP_RESOURCES', switch_lldp: 'SWITCH_LLDP', switch_port_inventory: 'SWITCH_PORT_INVENTORY' } as const)[run.owner]
        || (['mr_mesh_link', 'ac_mesh_link', 'fit_ap_optical', 'ac_fit_ap_resources', 'switch_lldp', 'switch_port_inventory'].includes(run.owner) && integerQuickPingIdText(task.session_id) !== integerQuickPingIdText(run.session_id))
        || !['ADMITTED', 'DISPATCH_CLAIMED', 'RUNNING', 'COMPLETED', 'RAW_ONLY', 'FAILED', 'CANCELLED', 'DRAIN_UNCONFIRMED'].includes(task.state)
        || !(task.outcome === null || ['OBSERVED', 'RAW_ONLY', 'FAILED', 'CANCELLED', 'DRAIN_UNCONFIRMED'].includes(task.outcome))
        || !(task.fact_count === null || Number.isSafeInteger(task.fact_count) && task.fact_count >= 0))) {
      throw new Error('Host 返回的运行标识或 Tasks 关联无效')
    }
    owners.add(run.owner)
  }
  return result
}
