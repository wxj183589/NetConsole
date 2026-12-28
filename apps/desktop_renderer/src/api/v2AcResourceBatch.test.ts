import { describe, expect, it, vi } from 'vitest'
import { getAcResourceBatch, stopAcResourceBatch } from './v2AcResourceBatch'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }))
vi.mock('./client', () => mocks)

const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32) }
const batchId = 'b'.repeat(32)
const item = {
  ac_id: '9007199254740994', address_id: '11', role: 'PRIMARY', address: '192.0.2.1', name: 'AC-1', state: 'observed',
  reason: null, task_id: '51', session_id: '52', fact_count: 4, raw_receipt_sha256: 'c'.repeat(64),
}
const running = { site_id: scope.siteId, launch_id: scope.launchId, batch_id: batchId, status: 'running', items: [item] }

describe('AC/FIT-AP resource batch status API', () => {
  it('keeps the exact integer scope and batch identity for status and stop', async () => {
    mocks.apiRequest.mockResolvedValueOnce(running).mockResolvedValueOnce({ ...running, status: 'cancelled', items: [{ ...item, state: 'cancelled' }] })
    await expect(getAcResourceBatch(scope)).resolves.toEqual(running)
    const stopped = await stopAcResourceBatch(scope, batchId)
    expect(stopped).toMatchObject({ status: 'cancelled', batch_id: batchId })
    expect(stopped.items[0]).toMatchObject({ task_id: '51', session_id: '52', fact_count: 4, raw_receipt_sha256: 'c'.repeat(64) })
    const [statusPath, statusOptions] = mocks.apiRequest.mock.calls[0]!
    expect(statusPath).toBe(`/api/v2/integer/catalog/ac-fit-ap-resources/batch/status?site_id=${scope.siteId}&requested_launch_id=${scope.launchId}`)
    expect(statusOptions).toEqual({ signal: undefined, coalesce: false })
    const [stopPath, stopOptions] = mocks.apiRequest.mock.calls[1]!
    expect(stopPath).toBe(`/api/v2/integer/catalog/ac-fit-ap-resources/batch/stop?site_id=${scope.siteId}&requested_launch_id=${scope.launchId}&batch_id=${batchId}`)
    expect(stopOptions).toEqual({ method: 'POST', signal: undefined, coalesce: false })
  })

  it('rejects duplicate AC rows and observed rows without durable evidence', async () => {
    mocks.apiRequest.mockResolvedValue({ ...running, items: [item, { ...item, address_id: '12' }] })
    await expect(getAcResourceBatch(scope)).rejects.toThrow('AC/FIT-AP 批量结果无效')
    mocks.apiRequest.mockResolvedValue({ ...running, items: [{ ...item, raw_receipt_sha256: null }] })
    await expect(getAcResourceBatch(scope)).rejects.toThrow('AC/FIT-AP 批量持久证据无效')
    mocks.apiRequest.mockResolvedValue({ ...running, items: [{ ...item, fact_count: null }] })
    await expect(getAcResourceBatch(scope)).rejects.toThrow('AC/FIT-AP 批量持久证据无效')
    mocks.apiRequest.mockResolvedValue({ ...running, items: [{ ...item, state: 'raw_only', fact_count: 1 }] })
    await expect(getAcResourceBatch(scope)).rejects.toThrow('AC/FIT-AP 批量持久证据无效')
  })

  it('rejects another batch from the same site and launch during exact readback', async () => {
    mocks.apiRequest.mockResolvedValueOnce({ ...running, batch_id: 'd'.repeat(32) }).mockResolvedValueOnce(running)
    await expect(getAcResourceBatch(scope, undefined, batchId)).rejects.toThrow('AC/FIT-AP 批量范围无效')
    await expect(getAcResourceBatch(scope, undefined, batchId)).resolves.toEqual(running)
  })
})
