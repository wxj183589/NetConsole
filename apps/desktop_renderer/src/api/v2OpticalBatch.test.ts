import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ start: vi.fn(), adapter: {} as Record<string, unknown> }))
vi.mock('../platform/runtime', () => ({ getPlatformAdapter: () => mocks.adapter }))

import { startOpticalBatch } from './v2OpticalBatch'

const targets = [
  { device_id: '9007199254740995', address_id: '9007199254741001', ac_id: '9007199254741005', role: 'PRIMARY' as const, address: '192.0.2.11' },
  { device_id: '9007199254740996', address_id: '9007199254741002', ac_id: '9007199254741005', role: 'PRIMARY' as const, address: '192.0.2.12' },
]

beforeEach(() => { mocks.start.mockReset(); mocks.adapter = { startV2OpticalBatch: mocks.start } })
afterEach(() => { mocks.start.mockReset(); mocks.adapter = {} })

it('submits all FIT-AP targets through one formal optical batch bridge call', async () => {
  mocks.start.mockResolvedValue({ status: 'accepted', batchId: 'a'.repeat(32) })

  const result = await startOpticalBatch(targets)

  expect(mocks.start).toHaveBeenCalledExactlyOnceWith(targets)
  expect(result).toEqual({ status: 'accepted', batchId: 'a'.repeat(32) })
})

it('does not emulate a batch when the Electron optical bridge is absent', async () => {
  mocks.adapter = {}
  await expect(startOpticalBatch(targets)).rejects.toThrow('当前桌面未提供正式 AP 批量采集入口')
})

it('rejects an unverified accepted batch identifier', async () => {
  mocks.start.mockResolvedValue({ status: 'accepted', batchId: 'not-a-batch' })
  await expect(startOpticalBatch(targets)).rejects.toThrow('AP 批量启动返回无效结果')
})

it('preserves an exact group identity on uncertain private ACK and rejects malformed tokens', async()=>{
  const batchId='b'.repeat(32)
  mocks.start.mockResolvedValueOnce({status:'unconfirmed',batchId})
  await expect(startOpticalBatch(targets)).resolves.toEqual({status:'unconfirmed',batchId})
  mocks.start.mockResolvedValueOnce({status:'unconfirmed',batchId:'wrong'})
  await expect(startOpticalBatch(targets)).rejects.toThrow('AP 批量启动返回无效结果')
})
