import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ start: vi.fn(), adapter: {} as Record<string, unknown> }))
vi.mock('../platform/runtime', () => ({
  getPlatformAdapter: () => mocks.adapter,
}))

import { startSwitchBatch } from './v2SwitchBatch'

const request = {
  operation: 'switch-port-inventory' as const,
  targets: [
    { device_id: '9', address_id: '12', role: 'PRIMARY' as const, address: '192.0.2.12' },
    { device_id: '10', address_id: '13', role: 'BACKUP' as const, address: '192.0.2.13' },
  ],
}

afterEach(() => {
  mocks.start.mockReset()
  mocks.adapter = { startV2SwitchBatch: mocks.start }
})

it('submits all switch targets through one Electron batch bridge call', async () => {
  mocks.adapter = { startV2SwitchBatch: mocks.start }
  mocks.start.mockResolvedValue({
    status: 'partial',
    items: request.targets.map(target => ({ ...target, status: 'observed' as const })),
  })

  const result = await startSwitchBatch(request)

  expect(mocks.start).toHaveBeenCalledExactlyOnceWith(request)
  expect(result.status).toBe('partial')
  expect(result.items).toHaveLength(2)
})

it('does not invent a batch when the Electron bridge is absent', async () => {
  mocks.adapter = {}
  await expect(startSwitchBatch(request)).rejects.toThrow('当前桌面未提供正式交换机批量采集入口')
})
