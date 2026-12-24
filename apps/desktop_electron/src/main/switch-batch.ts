import type {
  V2NativeCollectionResult,
  V2SwitchBatchItemResult,
  V2SwitchBatchResult,
  V2SwitchBatchTarget,
  V2SwitchBatchOperation,
  V2MeshBatchOperation,
} from '../shared/bridge'
import type { OwnedPersistentCatalog, LocalSshCredentialScope } from '../../scripts/persistent-catalog-launch.mjs'

type RunSwitchTarget = (target: V2SwitchBatchTarget, admitted?: () => void) => Promise<Pick<V2NativeCollectionResult, 'status' | 'task_id' | 'session_id' | 'fact_count' | 'raw_receipt_sha256'> & {
  /** Native switch owners currently call this field `count`; normalize it here. */
  readonly count?: number | null
  readonly reason?: V2SwitchBatchItemResult['reason']
}>

function terminalStatus(items: readonly V2SwitchBatchItemResult[], total: number): V2SwitchBatchResult['status'] {
  if (items.some(item => item.status === 'unconfirmed')) return 'unconfirmed'
  if (items.length === total && items.every(item => item.status === 'observed' || item.status === 'raw_only')) return 'completed'
  return items.some(item => item.status === 'observed' || item.status === 'raw_only') ? 'partial' : 'failed'
}

/**
 * Dispatch at most two exact targets per wave. Each target remains owned by
 * the existing native owner/scheduler callback; this helper only controls the
 * Electron-side admission wave and never retries an unconfirmed target. A
 * failed or unconfirmed target is retained in the result without suppressing
 * independent later targets.
 */
export async function runSwitchBatchInWaves(
  targets: readonly V2SwitchBatchTarget[], runTarget: RunSwitchTarget, serializeAdmission = false,
): Promise<V2SwitchBatchResult> {
  const items: V2SwitchBatchItemResult[] = []
  for (let offset = 0; offset < targets.length; offset += 2) {
    const wave = targets.slice(offset, offset + 2)
    let preceding = Promise.resolve()
    const results = await Promise.all(wave.map(async target => {
      const prior = preceding
      let admitted: () => void = () => {}
      if (serializeAdmission) preceding = new Promise<void>(resolve => { admitted = resolve })
      await prior
      try {
        const result = await runTarget(target, admitted)
        return {
          ...target,
          ...result,
          fact_count: result.fact_count ?? result.count ?? null,
        } satisfies V2SwitchBatchItemResult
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
export async function runConfirmedSwitchTarget(
  operation: V2SwitchBatchOperation | V2MeshBatchOperation, target: V2SwitchBatchTarget,
  owned: Pick<OwnedPersistentCatalog, 'siteId' | 'launchId' | 'localSshStatus' | 'prepareRuntimeCollection'>,
  isCurrent: () => boolean, captureStarted?: (recover?: () => Promise<boolean>) => void,
  bindPreparedRecovery?: (recover: () => Promise<boolean>) => void,
): Promise<V2NativeCollectionResult & { reason?: V2SwitchBatchItemResult['reason'] }> {
  const failed = (reason: V2SwitchBatchItemResult['reason']) => ({ status: 'failed' as const, reason })
  const exact = (saved: LocalSshCredentialScope) => saved.site_id === owned.siteId
    && saved.device_id === target.device_id && saved.address_id === target.address_id
    && saved.role === target.role && saved.address === target.address
  if (!isCurrent()) return { status: 'unconfirmed' }
  if (!owned.localSshStatus || !owned.prepareRuntimeCollection) return failed('saved_credential_unavailable')
  // The current registered role/IP and credential must agree *before* even
  // preparing an actual durable task; the backend checks again at dispatch.
  let saved: Awaited<ReturnType<NonNullable<OwnedPersistentCatalog['localSshStatus']>>>
  try { saved = await owned.localSshStatus(target.device_id, target.address_id) }
  catch { return failed('saved_credential_unavailable') }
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
  const cancelOwner = prepared.cancel
  async function rejectPrepared(reason: V2SwitchBatchItemResult['reason']) {
    try { return await cancelOwner() === 'cancelled' ? failed(reason) : { status: 'unconfirmed' as const, reason } }
    catch { return { status: 'unconfirmed' as const, reason } }
  }
  const scope = prepared.scope
  if (!isCurrent() || !('device_id' in scope) || String(scope.device_id) !== target.device_id
    || String(scope.address_id) !== target.address_id || String(scope.site_id) !== owned.siteId
    || scope.launch_id !== owned.launchId || scope.role !== target.role || scope.address !== target.address) {
    return rejectPrepared('target_changed')
  }
  const provided = await prepared.provideSaved(saved).catch(() => 'unconfirmed' as const)
  if (!isCurrent() || provided !== 'accepted') {
    const cancelled = await rejectPrepared('saved_credential_unavailable')
    return provided === 'unconfirmed' ? { ...cancelled, status: 'unconfirmed' } : cancelled
  }
  const capture = prepared.collect()
  captureStarted?.(recover)
  const result = await capture.catch(() => ({ status: 'unconfirmed' as const }))
  return result.status === 'failed' ? { ...result, status: 'unconfirmed' } : result
}
