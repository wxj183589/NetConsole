import { describe, expect, it, vi } from 'vitest'
import { executeConfigSaveForce, type ConfigSaveForcePlan, type ConfigSaveForceResult } from '../scripts/persistent-catalog-launch.mjs'
import { runConfirmedConfigSaveForce } from '../src/main/config-save-force'

const request = { deviceId: '9007199254740994', addressId: '41' }
const siteId = '8'
const launchId = 'a'.repeat(32)
const identity = { ...request, siteId, launchId, taskId: '51', sessionId: '61' }
const receipt = 'd'.repeat(64)

function fixture(kind: ConfigSaveForcePlan['kind'], role: string, major: number) {
  const target = { site_id: siteId, launch_id: launchId, device_id: request.deviceId, address_id: request.addressId,
    source_id: '9', generation_id: '10', local_device_id: request.deviceId, role: 'BACKUP' as const, address: '192.0.2.1' }
  const prepared = {
    scope: target, task_id: '51', session_id: '61',
    provide: vi.fn(async () => 'failed' as const),
    useSaved: vi.fn<() => Promise<'accepted' | 'failed' | 'unconfirmed'>>().mockResolvedValue('accepted'),
    execute: vi.fn<() => Promise<ConfigSaveForceResult | 'failed' | 'unconfirmed'>>().mockResolvedValue({
      site_id: siteId, launch_id: launchId, device_id: request.deviceId, address_id: request.addressId,
      task_id: '51', session_id: '61', status: 'observed', drain: 'DRAINED', raw_receipt_sha256: receipt,
    }),
    cancel: vi.fn(async () => 'drained' as const),
    recover: vi.fn<() => Promise<'drained' | 'unconfirmed' | 'failed'>>().mockResolvedValue('unconfirmed'),
  }
  const plan = { kind, target, command: 'save force' as const, software_version: 'Comware V' + major,
    profile_id: 'h3c.comware.v' + major + '.' + role + '.config-save-force.v1',
    confirm: vi.fn(async () => prepared),
  }
  const owned = { siteId, launchId, prepareConfigSaveForce: vi.fn(async () => plan), localSshStatus: vi.fn(async () => ({
    site_id: siteId, device_id: target.device_id, address_id: target.address_id, role: target.role,
    address: target.address, scope_key: 'b'.repeat(64), configured: true, unreadable: false,
  })) }
  return { plan, owned, prepared }
}

describe('Product configuration save entry', () => {
  it.each([
    ['ac', 'wireless_controller', 7], ['ac', 'wireless_controller', 9],
    ['switch', 'switch', 7], ['switch', 'switch', 9],
    ['mr', 'mobile_router', 7], ['mr', 'mobile_router', 9],
  ] as const)('confirms %s %s Comware %i before using the exact saved SSH scope', async (kind, role, major) => {
    const { plan, owned, prepared } = fixture(kind, role, major)
    const confirm = vi.fn(async (review: ConfigSaveForcePlan) => {
      expect(review).toBe(plan)
      expect(plan.confirm).not.toHaveBeenCalled()
      expect(prepared.execute).not.toHaveBeenCalled()
      return true
    })
    const result = await runConfirmedConfigSaveForce(request, owned, () => true, confirm)
    expect(confirm).toHaveBeenCalledOnce()
    expect(prepared.useSaved).toHaveBeenCalledExactlyOnceWith('b'.repeat(64))
    expect(prepared.provide).not.toHaveBeenCalled()
    expect(prepared.execute).toHaveBeenCalledOnce()
    expect(result).toEqual({ ...identity, status: 'observed', drain: 'DRAINED', rawReceiptSha256: receipt })
  })

  it('rejects AC with a switch profile before reading credentials or displaying confirmation', async () => {
    const { plan, owned, prepared } = fixture('ac', 'switch', 7)
    const confirm = vi.fn(async () => true)
    await expect(runConfirmedConfigSaveForce(request, owned, () => true, confirm)).resolves.toMatchObject({ status: 'failed' })
    expect(owned.localSshStatus).not.toHaveBeenCalled()
    expect(confirm).not.toHaveBeenCalled()
    expect(plan.confirm).not.toHaveBeenCalled()
    expect(prepared.execute).not.toHaveBeenCalled()
  })

  it('requires matching saved address role and explicit approval', async () => {
    const { plan, owned, prepared } = fixture('ac', 'wireless_controller', 9)
    const confirm = vi.fn(async () => false)
    const saved = await owned.localSshStatus()
    owned.localSshStatus.mockResolvedValueOnce({ ...saved, address: '192.0.2.2' })
    await expect(runConfirmedConfigSaveForce(request, owned, () => true, confirm)).resolves.toMatchObject({ status: 'failed' })
    expect(confirm).not.toHaveBeenCalled()
    await expect(runConfirmedConfigSaveForce(request, owned, () => true, confirm)).resolves.toMatchObject({ status: 'cancelled' })
    expect(confirm).toHaveBeenCalledOnce()
    expect(plan.confirm).not.toHaveBeenCalled()
    expect(prepared.useSaved).not.toHaveBeenCalled()
    expect(prepared.execute).not.toHaveBeenCalled()
  })

  it('retains task and session for a lost reply without executing again', async () => {
    const { owned, prepared } = fixture('ac', 'wireless_controller', 7)
    prepared.execute.mockResolvedValueOnce('unconfirmed')
    await expect(runConfirmedConfigSaveForce(request, owned, () => true, async () => true))
      .resolves.toEqual({ ...identity, status: 'unconfirmed', drain: 'DRAIN_PENDING' })
    expect(prepared.execute).toHaveBeenCalledOnce()
    expect(prepared.recover).toHaveBeenCalledOnce()
  })

  it.each([['drained', 'DRAINED'], ['unconfirmed', 'DRAIN_PENDING']] as const)(
    'keeps the actual launcher disconnect unconfirmed when exact recovery returns %s', async (recovery, drain) => {
      const { plan, owned, prepared } = fixture('ac', 'wireless_controller', 9)
      const fetch = vi.fn(async () => { throw new Error('synthetic loopback disconnect after dispatch') })
      prepared.execute.mockImplementationOnce(() => executeConfigSaveForce(
        'http://127.0.0.1:43120', 'e'.repeat(32), prepared, 'f'.repeat(32), fetch,
      ))
      prepared.recover.mockResolvedValueOnce(recovery)

      await expect(runConfirmedConfigSaveForce(request, owned, () => true, async () => true)).resolves.toEqual({
        ...identity, status: 'unconfirmed', drain,
      })

      expect(fetch).toHaveBeenCalledOnce()
      expect(plan.confirm).toHaveBeenCalledOnce()
      expect(prepared.useSaved).toHaveBeenCalledExactlyOnceWith('b'.repeat(64))
      expect(prepared.execute).toHaveBeenCalledOnce()
      expect(prepared.recover).toHaveBeenCalledOnce()
    },
  )

  it('keeps the exact Raw receipt when write execution is observed but SSH drain is unconfirmed', async () => {
    const { owned, prepared } = fixture('mr', 'mobile_router', 9)
    prepared.execute.mockResolvedValueOnce({
      site_id: siteId, launch_id: launchId, device_id: request.deviceId, address_id: request.addressId,
      task_id: identity.taskId, session_id: identity.sessionId, status: 'observed', drain: 'DRAIN_PENDING',
      raw_receipt_sha256: receipt,
    })
    prepared.recover.mockResolvedValueOnce('unconfirmed')

    await expect(runConfirmedConfigSaveForce(request, owned, () => true, async () => true)).resolves.toEqual({
      ...identity, status: 'observed', drain: 'DRAIN_PENDING', rawReceiptSha256: receipt,
    })

    expect(prepared.execute).toHaveBeenCalledOnce()
    expect(prepared.recover).toHaveBeenCalledOnce()
  })

  it('cancels a prepared task when the window stops before dispatch', async () => {
    const { plan, owned, prepared } = fixture('ac', 'wireless_controller', 7)
    let current = true
    plan.confirm.mockImplementationOnce(async () => { current = false; return prepared })
    await expect(runConfirmedConfigSaveForce(request, owned, () => current, async () => true))
      .resolves.toEqual({ ...identity, status: 'cancelled', drain: 'DRAINED' })
    expect(prepared.cancel).toHaveBeenCalledOnce()
    expect(prepared.useSaved).not.toHaveBeenCalled()
    expect(prepared.execute).not.toHaveBeenCalled()
  })
})
