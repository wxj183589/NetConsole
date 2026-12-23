import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ start: vi.fn(), adapter: {} as Record<string, unknown> }))
vi.mock('../platform/runtime', () => ({ getPlatformAdapter: () => mocks.adapter }))

import { startMeshBatch } from './v2MeshBatch'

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
  mocks.start.mockResolvedValue({ status: 'partial', items: request.targets.map(target => ({ ...target, status: 'observed' as const, raw_receipt_sha256: 'a'.repeat(64) })) })

  const result = await startMeshBatch(request)

  expect(mocks.start).toHaveBeenCalledExactlyOnceWith(request)
  expect(result.items).toHaveLength(2)
  expect(result.items.map(item => item.device_id)).toEqual(['9', '10'])
})

it('does not emulate a batch when the formal bridge is absent', async () => {
  mocks.adapter = {}
  await expect(startMeshBatch(request)).rejects.toThrow('当前桌面未提供正式 MESH 批量采集入口')
})
