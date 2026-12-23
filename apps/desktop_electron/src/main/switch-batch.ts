import type {
  V2NativeCollectionResult,
  V2SwitchBatchItemResult,
  V2SwitchBatchResult,
  V2SwitchBatchTarget,
} from '../shared/bridge'

type RunSwitchTarget = (target: V2SwitchBatchTarget) => Promise<Pick<V2NativeCollectionResult, 'status' | 'task_id' | 'session_id' | 'fact_count' | 'raw_receipt_sha256'> & {
  /** Native switch owners currently call this field `count`; normalize it here. */
  readonly count?: number | null
}>

function terminalStatus(items: readonly V2SwitchBatchItemResult[], total: number): V2SwitchBatchResult['status'] {
  if (items.some(item => item.status === 'unconfirmed')) return 'unconfirmed'
  if (items.length === total && items.every(item => item.status === 'observed' || item.status === 'raw_only')) return 'completed'
  return items.some(item => item.status === 'observed' || item.status === 'raw_only') ? 'partial' : 'failed'
}

/**
 * Dispatch at most two exact targets per wave. Each target remains owned by
 * the existing native owner/scheduler callback; this helper only controls the
 * Electron-side admission wave and never retries an unconfirmed target.
 */
export async function runSwitchBatchInWaves(
  targets: readonly V2SwitchBatchTarget[], runTarget: RunSwitchTarget,
): Promise<V2SwitchBatchResult> {
  const items: V2SwitchBatchItemResult[] = []
  for (let offset = 0; offset < targets.length; offset += 2) {
    const wave = targets.slice(offset, offset + 2)
    const results = await Promise.all(wave.map(async target => {
      try {
        const result = await runTarget(target)
        return {
          ...target,
          ...result,
          fact_count: result.fact_count ?? result.count ?? null,
        } satisfies V2SwitchBatchItemResult
      } catch {
        return { ...target, status: 'failed' } satisfies V2SwitchBatchItemResult
      }
    }))
    items.push(...results)
    if (results.some(item => item.status === 'unconfirmed' || item.status === 'failed')) {
      return { status: terminalStatus(items, targets.length), items }
    }
  }
  return { status: terminalStatus(items, targets.length), items }
}
