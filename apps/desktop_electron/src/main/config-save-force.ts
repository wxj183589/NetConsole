import { isConfigSaveForceProfile, type ConfigSaveForcePlan, type OwnedPersistentCatalog } from '../../scripts/persistent-catalog-launch.mjs'
import type { V2ConfigSaveForceRequest, V2ConfigSaveForceResult } from '../shared/bridge'

type ConfigSaveForceOwner = Pick<OwnedPersistentCatalog, 'siteId' | 'launchId' | 'prepareConfigSaveForce' | 'localSshStatus'>

export async function runConfirmedConfigSaveForce(
  request: V2ConfigSaveForceRequest,
  owned: ConfigSaveForceOwner,
  isCurrent: () => boolean,
  confirm: (plan: ConfigSaveForcePlan) => Promise<boolean>,
): Promise<V2ConfigSaveForceResult> {
  const { deviceId, addressId } = request
  const { siteId, launchId, prepareConfigSaveForce, localSshStatus } = owned
  const targetIdentity = { siteId, launchId, deviceId, addressId }
  if (!prepareConfigSaveForce || !localSshStatus) return { ...targetIdentity, status: 'failed' }

  try {
    const plan = await prepareConfigSaveForce(deviceId, addressId)
    if (typeof plan === 'string') return { ...targetIdentity, status: plan }
    const target = plan.target
    if (plan.command !== 'save force' || !isConfigSaveForceProfile(plan.kind, plan.profile_id)
      || target.site_id !== siteId || target.launch_id !== launchId
      || target.device_id !== deviceId || target.address_id !== addressId) return { ...targetIdentity, status: 'failed' }
    const saved = await localSshStatus(deviceId, addressId)
    if (typeof saved === 'string') return { ...targetIdentity, status: saved }
    if (saved.site_id !== siteId || saved.device_id !== deviceId || saved.address_id !== addressId
      || saved.role !== target.role || saved.address !== target.address || !saved.configured || saved.unreadable) {
      return { ...targetIdentity, status: 'failed' }
    }
    if (!isCurrent()) return { ...targetIdentity, status: 'unconfirmed' }
    const confirmed = await confirm(plan)
    if (!isCurrent()) return { ...targetIdentity, status: 'unconfirmed' }
    if (!confirmed) return { ...targetIdentity, status: 'cancelled' }
    const prepared = await plan.confirm()
    if (typeof prepared === 'string') return { ...targetIdentity, status: prepared }
    const identity = { ...targetIdentity, taskId: prepared.task_id, sessionId: prepared.session_id }
    const recoverDrain = async () => {
      const drain = await prepared.recover().catch(() => 'unconfirmed')
      return drain === 'drained' ? 'DRAINED' : 'DRAIN_PENDING'
    }
    const recover = async (): Promise<V2ConfigSaveForceResult> => ({
      ...identity, status: 'unconfirmed', drain: await recoverDrain(),
    })
    const cancel = async (status: 'failed' | 'cancelled'): Promise<V2ConfigSaveForceResult> => {
      const drain = await prepared.cancel().catch(() => 'unconfirmed')
      return drain === 'drained'
        ? { ...identity, status, drain: 'DRAINED' }
        : { ...identity, status: 'unconfirmed', drain: 'DRAIN_PENDING' }
    }
    try {
      if (!isCurrent()) return cancel('cancelled')
      const credential = await prepared.useSaved(saved.scope_key)
      if (credential === 'unconfirmed') return recover()
      if (credential === 'failed') return cancel('failed')
      if (!isCurrent()) return cancel('cancelled')
      const result = await prepared.execute()
      if (typeof result === 'string' || result.site_id !== siteId || result.launch_id !== launchId
        || result.device_id !== deviceId || result.address_id !== addressId
        || result.task_id !== identity.taskId || result.session_id !== identity.sessionId) return recover()
      const drain = result.drain === 'DRAIN_PENDING' ? await recoverDrain() : result.drain
      return { ...identity, status: result.status, drain,
        ...(result.raw_receipt_sha256 ? { rawReceiptSha256: result.raw_receipt_sha256 } : {}) }
    } catch {
      return recover()
    }
  } catch {
    return { ...targetIdentity, status: 'unconfirmed' }
  }
}
