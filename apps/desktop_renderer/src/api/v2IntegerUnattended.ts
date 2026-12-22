import { apiRequest } from './client'
import { integerQuickPingIdText, validIntegerId, type IntegerWireId } from './v2IntegerCatalog'

export interface IntegerUnattendedScope {
  siteId: IntegerWireId
  launchId: string
}
export const UNATTENDED_OWNERS = ['quick_ping', 'syslog', 'heartbeat', 'fit_ap_optical', 'switch_lldp'] as const
export type UnattendedOwner = typeof UNATTENDED_OWNERS[number]
const OWNER_STATES = [
  'NOT_CONFIGURED', 'NOT_STARTED', 'ATTEMPTED', 'OWNED', 'BUSY', 'UNKNOWN',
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

function scopePath(scope: IntegerUnattendedScope, operation: 'status' | 'stop'): string {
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
