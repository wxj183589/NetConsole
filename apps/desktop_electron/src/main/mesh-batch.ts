import type {
  V2MeshBatchItemResult,
  V2MeshBatchResult,
  V2MeshBatchTarget,
  V2NativeCollectionResult,
} from '../shared/bridge'

type RunMeshTarget = (target: V2MeshBatchTarget, admitted?: () => void) => Promise<Pick<V2NativeCollectionResult, 'status' | 'task_id' | 'session_id' | 'fact_count' | 'raw_receipt_sha256'> & {
  /** Native MR/AC owners currently call this field `count`; normalize it here. */
  readonly count?: number | null
  readonly reason?: V2MeshBatchItemResult["reason"]
}>

function terminalStatus(items: readonly V2MeshBatchItemResult[], total: number): V2MeshBatchResult['status'] {
  if (items.some(item => item.status === 'unconfirmed')) return 'unconfirmed'
  if (items.length === total && items.every(item => item.status === 'observed')) return 'completed'
  return items.some(item => item.status === 'observed' || item.status === 'raw_only') ? 'partial' : 'failed'
}
type SetMeshBatchCancellation = (cancel: (() => void) | undefined) => void

/** Keep MESH admission bounded while each target remains owned by the existing
 * native owner and scheduler. An unconfirmed/failed target is retained in the
 * result but does not stop independent later waves; it is never retried or
 * silently replaced with another management address.
 */
export async function runMeshBatchInWaves(
  targets: readonly V2MeshBatchTarget[], runTarget: RunMeshTarget, shouldCancel: () => boolean = () => false,
  serializeAdmission = false,
): Promise<V2MeshBatchResult> {
  const items: V2MeshBatchItemResult[] = []
  const cancelled = (): V2MeshBatchResult => ({status:items.some(item=>item.status==='unconfirmed')?'unconfirmed':'cancelled',items})
  for (let offset = 0; offset < targets.length; offset += 2) {
    if (shouldCancel()) return cancelled()
    const wave = targets.slice(offset, offset + 2)
    let preceding=Promise.resolve()
    const results = await Promise.all(wave.map(async target => {
      const prior=preceding
      let admitted:()=>void=()=>{}
      if(serializeAdmission)preceding=new Promise<void>(resolve=>{admitted=resolve})
      await prior
      try {
        if(serializeAdmission&&shouldCancel())return undefined
        const result = await runTarget(target, admitted)
        return {
          ...target,
          ...result,
          fact_count: result.fact_count ?? result.count ?? null,
        } satisfies V2MeshBatchItemResult
      } catch {
        return { ...target, status: 'failed' } satisfies V2MeshBatchItemResult
      } finally {admitted()}
    }))
    for(const result of results)if(result!==undefined)items.push(result)
    if(results.some(item=>item===undefined)||(offset + wave.length < targets.length && shouldCancel()))return cancelled()
  }
  return { status: terminalStatus(items, targets.length), items }
}

export async function runMeshBatchAfterConfirmation(
  targets: readonly V2MeshBatchTarget[],
  confirm: () => Promise<boolean>,
  isCurrent: () => boolean,
  setCancellation: SetMeshBatchCancellation,
  runTarget: RunMeshTarget,
): Promise<V2MeshBatchResult> {
  let cancelled = false
  setCancellation(() => { cancelled = true })
  try {
    const confirmed = await confirm()
    if (cancelled) return { status: 'cancelled', items: [] }
    if (!isCurrent()) return { status: 'unconfirmed', items: [] }
    if (!confirmed) return { status: 'cancelled', items: [] }
    return await runMeshBatchInWaves(targets, (target, admitted) => runTarget(target, admitted), () => cancelled, true)
  } finally {
    setCancellation(undefined)
  }
}
