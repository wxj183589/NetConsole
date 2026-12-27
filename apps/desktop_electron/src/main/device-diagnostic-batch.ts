import type { V2NativeCollectionResult } from '../shared/bridge'

export interface DeviceDiagnosticBatchTarget {
  readonly device_id: string
  readonly address_id: string
}

export interface DeviceDiagnosticBatchItem extends DeviceDiagnosticBatchTarget {
  readonly status: V2NativeCollectionResult['status'] | 'not_submitted'
  readonly task_id?: V2NativeCollectionResult['task_id']
  readonly session_id?: V2NativeCollectionResult['session_id']
  readonly fact_count?: V2NativeCollectionResult['fact_count']
  readonly raw_receipt_sha256?: V2NativeCollectionResult['raw_receipt_sha256']
}

export interface DeviceDiagnosticBatchResult {
  readonly status: 'completed' | 'partial' | 'failed' | 'cancelled' | 'unconfirmed'
  readonly items: readonly DeviceDiagnosticBatchItem[]
}

type RunDeviceDiagnosticTarget = (target: DeviceDiagnosticBatchTarget) => Promise<V2NativeCollectionResult>

function batchStatus(items: readonly DeviceDiagnosticBatchItem[], total: number): DeviceDiagnosticBatchResult['status'] {
  if (items.some(item => item.status === 'unconfirmed')) return 'unconfirmed'
  if (items.length === total && items.every(item => item.status === 'observed' || item.status === 'raw_only')) return 'completed'
  if (items.some(item => item.status === 'observed' || item.status === 'raw_only')) return 'partial'
  if (items.length > 0 && items.every(item => item.status === 'cancelled' || item.status === 'not_submitted')) return 'cancelled'
  return 'failed'
}

const validIntegerId = (value: unknown): value is string => typeof value === 'string'
  && /^[1-9][0-9]{0,18}$/.test(value) && BigInt(value) <= 9_223_372_036_854_775_807n

export function validateDeviceDiagnosticBatchTargets(value: unknown): readonly DeviceDiagnosticBatchTarget[] | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)
    || Object.keys(value).sort().join(',') !== 'targets') return undefined
  const targets = (value as { targets?: unknown }).targets
  if (!Array.isArray(targets) || targets.length < 1 || targets.length > 64) return undefined

  const seen = new Set<string>()
  const validated: DeviceDiagnosticBatchTarget[] = []
  for (const candidate of targets) {
    if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)
      || Object.keys(candidate).sort().join(',') !== 'address_id,device_id'
      || !validIntegerId((candidate as DeviceDiagnosticBatchTarget).device_id)
      || !validIntegerId((candidate as DeviceDiagnosticBatchTarget).address_id)) return undefined
    const target = candidate as DeviceDiagnosticBatchTarget
    const key = `${target.device_id}:${target.address_id}`
    if (seen.has(key)) return undefined
    seen.add(key)
    validated.push({ device_id: target.device_id, address_id: target.address_id })
  }
  return validated
}

/**
 * Runs one exact V2 device-diagnostic collection at a time. Each result keeps
 * the task/session identity and Raw receipt returned by its native owner. An
 * unconfirmed result stops admission because the preceding task's outcome is
 * unknown. Later targets are explicitly marked as not submitted.
 */
export async function runDeviceDiagnosticBatch(
  targets: readonly DeviceDiagnosticBatchTarget[],
  runTarget: RunDeviceDiagnosticTarget,
): Promise<DeviceDiagnosticBatchResult> {
  const items: DeviceDiagnosticBatchItem[] = []

  for (const target of targets) {
    let result: V2NativeCollectionResult
    try {
      result = await runTarget(target)
    } catch {
      result = { status: 'unconfirmed' }
    }

    items.push({ ...target, ...result })
    if (result.status === 'unconfirmed') {
      items.push(...targets.slice(items.length).map(remaining => ({ ...remaining, status: 'not_submitted' as const })))
      break
    }
  }

  return { status: batchStatus(items, targets.length), items }
}

export async function requestDeviceDiagnosticBatch(
  value: unknown,
  isAuthorized: () => boolean,
  confirmTargets: (targets: readonly DeviceDiagnosticBatchTarget[]) => Promise<boolean>,
  runTarget: RunDeviceDiagnosticTarget,
): Promise<DeviceDiagnosticBatchResult> {
  const targets = validateDeviceDiagnosticBatchTargets(value)
  if (!targets || !isAuthorized()) return { status: 'failed', items: [] }
  if (!await confirmTargets(targets)) {
    return { status: 'cancelled', items: targets.map(target => ({ ...target, status: 'cancelled' })) }
  }
  return runDeviceDiagnosticBatch(targets, async target => {
    if (!isAuthorized()) return { status: 'unconfirmed' }
    return runTarget(target)
  })
}
