import type { V2NativeCollectionResult } from '../shared/bridge'

export interface DeviceDiagnosticBatchTarget {
  readonly device_id: string
  readonly address_id: string
  readonly role: 'PRIMARY' | 'BACKUP'
  readonly address: string
}

export interface DeviceDiagnosticBatchItem extends DeviceDiagnosticBatchTarget {
  readonly status: V2NativeCollectionResult['status'] | 'not_submitted'
  readonly task_id?: V2NativeCollectionResult['task_id']
  readonly session_id?: V2NativeCollectionResult['session_id']
  readonly fact_count?: V2NativeCollectionResult['fact_count']
  readonly raw_receipt_sha256?: V2NativeCollectionResult['raw_receipt_sha256']
}

export interface DeviceDiagnosticBatchResult {
  readonly status: 'completed' | 'partial' | 'failed' | 'unconfirmed'
  readonly items: readonly DeviceDiagnosticBatchItem[]
}

type RunDeviceDiagnosticTarget = (target: DeviceDiagnosticBatchTarget) => Promise<V2NativeCollectionResult>

function batchStatus(items: readonly DeviceDiagnosticBatchItem[], total: number): DeviceDiagnosticBatchResult['status'] {
  if (items.some(item => item.status === 'unconfirmed')) return 'unconfirmed'
  if (items.length === total && items.every(item => item.status === 'observed' || item.status === 'raw_only')) return 'completed'
  if (items.some(item => item.status === 'observed' || item.status === 'raw_only')) return 'partial'
  return 'failed'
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
