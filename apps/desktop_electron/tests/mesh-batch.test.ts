import { describe, expect, it, vi } from 'vitest'

import { runMeshBatchAfterConfirmation, runMeshBatchInWaves } from '../src/main/mesh-batch'

const targets = [
  { device_id: '11', address_id: '21', role: 'PRIMARY' as const, address: '192.0.2.11' },
  { device_id: '12', address_id: '22', role: 'BACKUP' as const, address: '192.0.2.12' },
  { device_id: '13', address_id: '23', role: 'PRIMARY' as const, address: '192.0.2.13' },
]

describe('MESH batch Electron admission waves', () => {
  it('cancels during operator confirmation without starting a target', async () => {
    let resolveConfirmation!: (confirmed: boolean) => void
    const confirmation = new Promise<boolean>(resolve => { resolveConfirmation = resolve })
    let cancel: (() => void) | undefined
    const runTarget = vi.fn(async () => ({ status: 'observed' as const }))
    const pending = runMeshBatchAfterConfirmation(
      targets, () => confirmation, () => true, handler => { cancel = handler }, runTarget,
    )

    cancel?.()
    resolveConfirmation(true)

    await expect(pending).resolves.toEqual({ status: 'cancelled', items: [] })
    expect(runTarget).not.toHaveBeenCalled()
    expect(cancel).toBeUndefined()
  })

  it('enters two targets together and retains each target result', async () => {
    let active = 0
    let maximumActive = 0
    const entered: string[] = []
    let release!: () => void
    const gate = new Promise<void>(resolve => { release = resolve })
    const runTarget = vi.fn(async target => {
      entered.push(target.device_id)
      active += 1
      maximumActive = Math.max(maximumActive, active)
      if (entered.length === 2) release()
      await gate
      active -= 1
      return target.device_id === '11'
        ? { status: 'observed' as const, task_id: '51', session_id: '61', count: 3, raw_receipt_sha256: 'a'.repeat(64) }
        : { status: 'raw_only' as const, task_id: '52', session_id: '62', count: null, raw_receipt_sha256: 'b'.repeat(64) }
    })

    const result = await runMeshBatchInWaves(targets.slice(0, 2), runTarget)

    expect(maximumActive).toBe(2)
    expect(entered).toEqual(['11', '12'])
    expect(runTarget).toHaveBeenCalledTimes(2)
    expect(result).toMatchObject({ status: 'completed', items: [
      { device_id: '11', status: 'observed' },
      { device_id: '12', status: 'raw_only' },
    ] })
    expect(result.items).toMatchObject([
      { task_id: '51', session_id: '61', fact_count: 3, raw_receipt_sha256: 'a'.repeat(64) },
      { task_id: '52', session_id: '62', fact_count: null, raw_receipt_sha256: 'b'.repeat(64) },
    ])
  })

  it('continues later waves after one failed target and summarizes partial success', async () => {
    const runTarget = vi.fn(async target => ({
      status: target.device_id === '11' ? 'failed' as const : 'observed' as const,
    }))

    const result = await runMeshBatchInWaves(targets, runTarget)

    expect(runTarget).toHaveBeenCalledTimes(3)
    expect(runTarget.mock.calls.map(([target]) => target.device_id)).toEqual(['11', '12', '13'])
    expect(result.status).toBe('partial')
    expect(result.items.map(item => item.status)).toEqual(['failed', 'observed', 'observed'])
  })

  it('continues later waves after one unconfirmed target and preserves unconfirmed status', async () => {
    const runTarget = vi.fn(async target => ({ status: target.device_id === '11' ? 'unconfirmed' as const : 'observed' as const }))

    const result = await runMeshBatchInWaves(targets, runTarget)

    expect(runTarget).toHaveBeenCalledTimes(3)
    expect(runTarget.mock.calls.map(([target]) => target.device_id)).toEqual(['11', '12', '13'])
    expect(result.status).toBe('unconfirmed')
    expect(result.items.map(item => item.status)).toEqual(['unconfirmed', 'observed', 'observed'])
  })

  it('stops before the next wave while retaining completed target evidence', async () => {
    let cancel = false
    const runTarget = vi.fn(async target => ({ status: 'observed' as const, task_id: target.device_id }))

    const result = await runMeshBatchInWaves(targets, runTarget, () => cancel)

    expect(result.status).toBe('completed')
    cancel = true
    const cancelled = await runMeshBatchInWaves(targets, runTarget, () => cancel)
    expect(cancelled).toEqual({ status: 'cancelled', items: [] })

    cancel = false
    const partial = await runMeshBatchInWaves(targets, async target => {
      cancel = true
      return { status: 'observed' as const, task_id: target.device_id }
    }, () => cancel)
    expect(partial.status).toBe('cancelled')
    expect(partial.items.map(item => item.device_id)).toEqual(['11', '12'])
    expect(runTarget).toHaveBeenCalledTimes(3)
  })
})
