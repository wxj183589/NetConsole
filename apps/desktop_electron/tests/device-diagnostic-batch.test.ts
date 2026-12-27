import { describe, expect, it, vi } from 'vitest'

import { requestDeviceDiagnosticBatch, runDeviceDiagnosticBatch, validateDeviceDiagnosticBatchTargets } from '../src/main/device-diagnostic-batch'

const targets = [
  { device_id: '31', address_id: '41' },
  { device_id: '32', address_id: '42' },
  { device_id: '33', address_id: '43' },
]

describe('V2 device diagnostic batch', () => {
  it('keeps earlier task and Raw receipt links and leaves later targets unsubmitted after an unconfirmed result', async () => {
    const runTarget = vi.fn()
      .mockResolvedValueOnce({
        status: 'observed' as const,
        task_id: '101',
        session_id: '201',
        fact_count: 2,
        raw_receipt_sha256: 'a'.repeat(64),
      })
      .mockResolvedValueOnce({ status: 'unconfirmed' as const, task_id: '102', session_id: '202' })

    const result = await runDeviceDiagnosticBatch(targets, runTarget)

    expect(runTarget).toHaveBeenCalledTimes(2)
    expect(runTarget.mock.calls.map(([target]) => target.device_id)).toEqual(['31', '32'])
    expect(result).toEqual({
      status: 'unconfirmed',
      items: [
        { ...targets[0], status: 'observed', task_id: '101', session_id: '201', fact_count: 2, raw_receipt_sha256: 'a'.repeat(64) },
        { ...targets[1], status: 'unconfirmed', task_id: '102', session_id: '202' },
        { ...targets[2], status: 'not_submitted' },
      ],
    })
  })

  it('continues after a confirmed target failure and reports preserved partial results', async () => {
    const runTarget = vi.fn(async target => target.device_id === '31'
      ? { status: 'failed' as const, task_id: '101', session_id: '201' }
      : { status: 'raw_only' as const, task_id: '102', session_id: '202', raw_receipt_sha256: 'b'.repeat(64) })

    const result = await runDeviceDiagnosticBatch(targets.slice(0, 2), runTarget)

    expect(runTarget).toHaveBeenCalledTimes(2)
    expect(result.status).toBe('partial')
    expect(result.items).toMatchObject([
      { device_id: '31', status: 'failed', task_id: '101', session_id: '201' },
      { device_id: '32', status: 'raw_only', task_id: '102', session_id: '202', raw_receipt_sha256: 'b'.repeat(64) },
    ])
  })

  it('converts a thrown dispatch result to unconfirmed and does not retry it', async () => {
    const runTarget = vi.fn().mockRejectedValue(new Error('dispatch outcome unavailable'))

    const result = await runDeviceDiagnosticBatch(targets, runTarget)

    expect(runTarget).toHaveBeenCalledTimes(1)
    expect(result).toEqual({
      status: 'unconfirmed',
      items: [
        { ...targets[0], status: 'unconfirmed' },
        { ...targets[1], status: 'not_submitted' },
        { ...targets[2], status: 'not_submitted' },
      ],
    })
  })

  it('requires an authorized Host request and validates the exact bounded integer target set before confirmation', async () => {
    const authorized = vi.fn(() => true)
    const confirm = vi.fn(async () => true)
    const runTarget = vi.fn(async () => ({ status: 'raw_only' as const, raw_receipt_sha256: 'c'.repeat(64) }))
    const request = { targets: targets.slice(0, 2) }

    await expect(requestDeviceDiagnosticBatch(request, authorized, confirm, runTarget)).resolves.toMatchObject({ status: 'completed' })
    expect(authorized).toHaveBeenCalledTimes(3)
    expect(confirm).toHaveBeenCalledExactlyOnceWith(targets.slice(0, 2))
    expect(runTarget).toHaveBeenCalledTimes(2)

    expect(validateDeviceDiagnosticBatchTargets({ targets: [{ device_id: '0', address_id: '41' }] })).toBeUndefined()
    expect(validateDeviceDiagnosticBatchTargets({ targets: [{ device_id: '31', address_id: '41' }, { device_id: '31', address_id: '41' }] })).toBeUndefined()
    expect(validateDeviceDiagnosticBatchTargets({ targets: [{ device_id: '9223372036854775808', address_id: '41' }] })).toBeUndefined()
    const denied = vi.fn(() => false)
    await expect(requestDeviceDiagnosticBatch(request, denied, confirm, runTarget)).resolves.toEqual({ status: 'failed', items: [] })
    expect(confirm).toHaveBeenCalledOnce()
  })

  it('does not admit any target when the Host confirmation is cancelled', async () => {
    const runTarget = vi.fn()
    const result = await requestDeviceDiagnosticBatch({ targets: targets.slice(0, 2) }, () => true, async () => false, runTarget)

    expect(result).toEqual({ status: 'cancelled', items: [
      { ...targets[0], status: 'cancelled' },
      { ...targets[1], status: 'cancelled' },
    ] })
    expect(runTarget).not.toHaveBeenCalled()
  })
})
