import type {
  V2SwitchBatchItemResult,
  V2SwitchBatchResult,
  V2SwitchBatchTarget,
  V2SwitchBatchOperation,
  V2MeshBatchOperation,
  V2NativeCollectionResult,
} from '../shared/bridge'
import type { OwnedPersistentCatalog, LocalSshCredentialScope, V2SwitchStopProof } from '../../scripts/persistent-catalog-launch.mjs'

export type SwitchTargetResult = Pick<V2SwitchBatchItemResult,'status'|'task_id'|'session_id'|'fact_count'|'raw_receipt_sha256'|'reason'> & {
  readonly count?:number|null
  readonly drainConfirmed?:boolean
}
type RunSwitchTarget = (target:V2SwitchBatchTarget,admitted?:()=>void) => Promise<SwitchTargetResult>

function terminalStatus(items:readonly V2SwitchBatchItemResult[],total:number):V2SwitchBatchResult['status'] {
  if(items.some(item=>item.status==='unconfirmed'))return 'unconfirmed'
  if(items.length===total&&items.every(item=>item.status==='observed'||item.status==='raw_only'))return 'completed'
  if(items.some(item=>item.status==='observed'||item.status==='raw_only'))return 'partial'
  if(items.every(item=>item.status==='cancelled'||item.status==='not_submitted'))return 'cancelled'
  return 'failed'
}

/**
 * Dispatch at most two exact targets per wave. Each target remains owned by
 * the existing native owner/scheduler callback; this helper only controls the
 * Electron-side admission wave and never retries an unconfirmed target. A
 * failed or unconfirmed target is retained in the result without suppressing
 * independent later targets.
 */
export async function runSwitchBatchInWaves(
  targets: readonly V2SwitchBatchTarget[], runTarget: RunSwitchTarget, serializeAdmission = false, signal?:AbortSignal,
): Promise<V2SwitchBatchResult> {
  const items: V2SwitchBatchItemResult[] = []
  for (let offset = 0; offset < targets.length; offset += 2) {
    if(signal?.aborted){
      items.push(...targets.slice(offset).map(target=>({...target,status:'not_submitted' as const})))
      break
    }
    const wave = targets.slice(offset, offset + 2)
    let preceding = Promise.resolve()
    const results = await Promise.all(wave.map(async target => {
      const prior = preceding
      let admitted: () => void = () => {}
      if (serializeAdmission) preceding = new Promise<void>(resolve => { admitted = resolve })
      await prior
      try {
        if(signal?.aborted)return {...target,status:'not_submitted'} satisfies V2SwitchBatchItemResult
        const {drainConfirmed:_private, count, ...result}=await runTarget(target,admitted)
        return {...target,...result,fact_count:result.fact_count??count??null} satisfies V2SwitchBatchItemResult
      } catch {
        return { ...target, status: 'failed' } satisfies V2SwitchBatchItemResult
      } finally {
        admitted()
      }
    }))
    items.push(...results)
  }
  return { status: terminalStatus(items, targets.length), items }
}


/** Run the one target that the operator explicitly confirmed, with saved
 * local credentials only. No fallback address, modal, or duplicate scheduler.
 */
function exactStoppedResult(proof:V2SwitchStopProof|undefined):SwitchTargetResult {
  if(!proof)return {status:'unconfirmed'}
  const identity={task_id:proof.task_id,session_id:proof.session_id}
  if(proof.drain!=='DRAINED')return {...identity,status:'unconfirmed'}
  if(proof.state==='CANCELLED'&&proof.outcome==='CANCELLED'&&proof.fact_count===null)
    return {...identity,status:'cancelled',reason:'cancelled',...(proof.raw_receipt_sha256?{raw_receipt_sha256:proof.raw_receipt_sha256}:{}),drainConfirmed:true}
  if(proof.state==='FAILED'&&proof.outcome==='FAILED'&&proof.fact_count===null)
    return {...identity,status:'failed',drainConfirmed:true}
  if(proof.raw_receipt_sha256&&proof.state==='RAW_ONLY'&&proof.outcome==='RAW_ONLY'&&proof.fact_count===null)
    return {...identity,status:'raw_only',fact_count:null,raw_receipt_sha256:proof.raw_receipt_sha256,drainConfirmed:true}
  if(proof.raw_receipt_sha256&&proof.state==='COMPLETED'&&proof.outcome==='OBSERVED'&&proof.fact_count!==null)
    return {...identity,status:'observed',fact_count:proof.fact_count,raw_receipt_sha256:proof.raw_receipt_sha256,drainConfirmed:true}
  return {...identity,status:'unconfirmed'}
}

export function runConfirmedSwitchTarget(
  operation: V2MeshBatchOperation,target:V2SwitchBatchTarget,
  owned: Pick<OwnedPersistentCatalog, 'siteId' | 'launchId' | 'localSshStatus' | 'prepareRuntimeCollection'>,
  isCurrent:()=>boolean,captureStarted?:(recover?:()=>Promise<boolean>)=>void,
  bindPreparedRecovery?:(recover:()=>Promise<boolean>)=>void,
):Promise<V2NativeCollectionResult & {reason?:V2SwitchBatchItemResult['reason']}>
export function runConfirmedSwitchTarget(
  operation: V2SwitchBatchOperation,target:V2SwitchBatchTarget,
  owned: Pick<OwnedPersistentCatalog, 'siteId' | 'launchId' | 'localSshStatus' | 'prepareRuntimeCollection'>,
  isCurrent:()=>boolean,captureStarted?:(recover?:()=>Promise<boolean>)=>void,
  signal?:AbortSignal,
):Promise<SwitchTargetResult>
export async function runConfirmedSwitchTarget(
  operation:V2SwitchBatchOperation|V2MeshBatchOperation,target:V2SwitchBatchTarget,
  owned: Pick<OwnedPersistentCatalog, 'siteId' | 'launchId' | 'localSshStatus' | 'prepareRuntimeCollection'>,
  isCurrent:()=>boolean,captureStarted?:(recover?:()=>Promise<boolean>)=>void,
  signalOrBind?:AbortSignal|((recover:()=>Promise<boolean>)=>void),
):Promise<SwitchTargetResult>{
  const signal=typeof signalOrBind==='function'?undefined:signalOrBind
  const bindPreparedRecovery=typeof signalOrBind==='function'?signalOrBind:undefined
  const failed = (reason: V2SwitchBatchItemResult['reason']) => ({ status: 'failed' as const, reason })
  const skipped=()=>({status:'not_submitted' as const,drainConfirmed:true})
  const exact = (saved: LocalSshCredentialScope) => saved.site_id === owned.siteId
    && saved.device_id === target.device_id && saved.address_id === target.address_id
    && saved.role === target.role && saved.address === target.address
  if(signal?.aborted)return skipped()
  if (!isCurrent()) return { status: 'unconfirmed' }
  if (!owned.localSshStatus || !owned.prepareRuntimeCollection) return failed('saved_credential_unavailable')
  let saved: Awaited<ReturnType<NonNullable<OwnedPersistentCatalog['localSshStatus']>>>
  try { saved = await owned.localSshStatus(target.device_id, target.address_id) }
  catch { return signal?.aborted?skipped():failed('saved_credential_unavailable') }
  if(signal?.aborted)return skipped()
  if (!isCurrent()) return { status: 'unconfirmed' }
  if (typeof saved === 'string') return failed('saved_credential_unavailable')
  if (!exact(saved)) return failed('target_changed')
  if (!saved.configured || saved.unreadable) return failed('saved_credential_unavailable')
  const prepared = await owned.prepareRuntimeCollection(operation, target.device_id, target.address_id)
    .catch(() => 'unconfirmed' as const)
  if (typeof prepared === 'string') return { status: prepared }
  const mesh=operation==='mr-mesh-link'||operation==='ac-mesh-link'
  const recover=prepared.recover?()=>prepared.recover!(mesh):undefined
  if(mesh&&recover)bindPreparedRecovery?.(recover)
  const cancelPrepared=prepared.cancel
  async function rejectPrepared(reason: V2SwitchBatchItemResult['reason']) {
    try { return await cancelPrepared() === 'cancelled' ? failed(reason) : { status: 'unconfirmed' as const, reason } }
    catch { return { status: 'unconfirmed' as const, reason } }
  }
  const scope = prepared.scope
  if (!isCurrent() || !('device_id' in scope) || String(scope.device_id) !== target.device_id
    || String(scope.address_id) !== target.address_id || String(scope.site_id) !== owned.siteId
    || scope.launch_id !== owned.launchId || scope.role !== target.role || scope.address !== target.address) {
    return rejectPrepared('target_changed')
  }
  // The private prepared action carries the exact dispatch, not a renderer
  // supplied task id. A stop received during credentials cannot start a task.
  let capturing=false
  let stopPending:Promise<V2SwitchStopProof|undefined>|undefined
  const requestStop=()=>{stopPending??=prepared.stop?.().catch(()=>undefined)??Promise.resolve(undefined)}
  const finishStop=async()=>{
    if(!capturing){
      capturing=true
      captureStarted?.(prepared.stop?async()=>(await prepared.stop!())?.drain==='DRAINED':undefined)
    }
    requestStop()
    let proof=await stopPending
    if(proof?.drain!=='DRAINED')proof=await prepared.stop?.().catch(()=>undefined)
    return exactStoppedResult(proof)
  }
  signal?.addEventListener('abort',requestStop,{once:true})
  try{
    if(signal?.aborted)return finishStop()
    const provided=await prepared.provideSaved(saved).catch(()=>'unconfirmed' as const)
    if(signal?.aborted)return finishStop()
    if (!isCurrent() || provided !== 'accepted') {
      const cancelled = await rejectPrepared('saved_credential_unavailable')
      return provided === 'unconfirmed' ? { ...cancelled, status: 'unconfirmed' } : cancelled
    }
    const capture = prepared.collect()
    capturing=true
    captureStarted?.(recover)
    const result = await capture.catch(() => ({ status: 'unconfirmed' as const }))
    if(signal?.aborted){
      // Keep a proven ordinary result; do not turn a completed sibling into a
      // cancellation. Still wait for its exact stop request before releasing UI.
      const stopped=await finishStop()
      if(result.status==='observed')return result
      if(result.status==='raw_only')return stopped.status==='cancelled'&&String(stopped.task_id)===String(result.task_id)
        &&String(stopped.session_id)===String(result.session_id)&&stopped.raw_receipt_sha256===result.raw_receipt_sha256?stopped:result
      return stopped
    }
    return result.status === 'failed' ? { ...result, status: 'unconfirmed' } : result
  }finally{signal?.removeEventListener('abort',requestStop)}
}
