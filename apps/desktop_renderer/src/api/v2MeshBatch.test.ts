import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ start: vi.fn(), adapter: {} as Record<string, unknown> }))
vi.mock('../platform/runtime', () => ({ getPlatformAdapter: () => mocks.adapter }))

import { cancelMeshBatch, startMeshBatch } from './v2MeshBatch'

const request = {
  operation: 'mr-mesh-link' as const,
  targets: [
    { device_id: '9', address_id: '12', role: 'PRIMARY' as const, address: '192.0.2.12' },
    { device_id: '10', address_id: '13', role: 'BACKUP' as const, address: '192.0.2.13' },
  ],
}

beforeEach(() => { mocks.start.mockReset(); mocks.adapter = { startV2MeshBatch: mocks.start } })
afterEach(() => { mocks.start.mockReset(); mocks.adapter = {} })

it('submits AC/MR targets through one formal desktop bridge call', async () => {
  mocks.start.mockResolvedValue({ status: 'partial', items: request.targets.map((target, index) => ({
    ...target, status: 'observed' as const, task_id: String(index + 51), session_id: String(index + 61), fact_count: index + 1, raw_receipt_sha256: `${index + 1}`.repeat(64),
  })) })

  const result = await startMeshBatch(request)

  expect(mocks.start).toHaveBeenCalledExactlyOnceWith(request)
  expect(result.items).toHaveLength(2)
  expect(result.items.map(item => item.device_id)).toEqual(['9', '10'])
  expect(result.items.map(item => item.raw_receipt_sha256)).toEqual(['1'.repeat(64), '2'.repeat(64)])
  expect(result.items.map(item => item.fact_count)).toEqual([1, 2])
})

it('rejects an invalid MESH Raw receipt identity', async () => {
  mocks.start.mockResolvedValue({ status: 'partial', items: [{ ...request.targets[0], status: 'raw_only', raw_receipt_sha256: 'not-a-sha256' }] })

  await expect(startMeshBatch(request)).rejects.toThrow('MESH 批量采集返回无效结果')
})

it('rejects an observed MESH result without Facts evidence', async () => {
  mocks.start.mockResolvedValue({ status: 'completed', items: [{
    ...request.targets[0], status: 'observed', task_id: '51', session_id: '61', raw_receipt_sha256: 'a'.repeat(64),
  }] })

  await expect(startMeshBatch(request)).rejects.toThrow('MESH 批量采集返回无效结果')
})

it('rejects evidence returned for a target outside the submitted MESH scope', async () => {
  mocks.start.mockResolvedValue({ status: 'completed', items: [{
    ...request.targets[0], device_id: '99', status: 'observed', task_id: '51', session_id: '61',
    fact_count: 1, raw_receipt_sha256: 'a'.repeat(64),
  }] })

  await expect(startMeshBatch(request)).rejects.toThrow('MESH 批量采集返回无效结果')
})

it('preserves an operator cancellation returned by the desktop bridge', async () => {
  mocks.start.mockResolvedValue({ status: 'cancelled', items: [] })

  await expect(startMeshBatch(request)).resolves.toMatchObject({ status: 'cancelled', items: [] })
})

it('does not emulate a batch when the formal bridge is absent', async () => {
  mocks.adapter = {}
  await expect(startMeshBatch(request)).rejects.toThrow('当前桌面未提供正式 MESH 批量采集入口')
})

it('forwards a formal batch cancellation request to Electron', async () => {
  const cancel = vi.fn().mockResolvedValue({ status: 'requested' })
  mocks.adapter = { startV2MeshBatch: mocks.start, cancelV2MeshBatch: cancel }

  await expect(cancelMeshBatch()).resolves.toEqual({ status: 'requested' })
  expect(cancel).toHaveBeenCalledExactlyOnceWith()
})

it('rejects completed aggregate with RAW_ONLY, and cancelled aggregate hiding uncertain drain',async()=>{
  const first={...request.targets[0],status:'raw_only',task_id:'51',session_id:'61',fact_count:null,raw_receipt_sha256:'a'.repeat(64)}
  const second={...request.targets[1],status:'observed',task_id:'52',session_id:'62',fact_count:1,raw_receipt_sha256:'b'.repeat(64)}
  mocks.start.mockResolvedValue({status:'completed',items:[first,second]})
  await expect(startMeshBatch(request)).rejects.toThrow('未全部核证')
  mocks.start.mockResolvedValue({status:'partial',items:[first,second]})
  expect((await startMeshBatch(request)).status).toBe('partial')
  mocks.start.mockResolvedValue({status:'cancelled',items:[{...request.targets[0],status:'unconfirmed'}]})
  await expect(startMeshBatch(request)).rejects.toThrow('未确认目标')
})
