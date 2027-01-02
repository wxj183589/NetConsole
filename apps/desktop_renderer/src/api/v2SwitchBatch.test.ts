import { afterEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ start: vi.fn(), adapter: {} as Record<string, unknown> }))
vi.mock('../platform/runtime', () => ({
  getPlatformAdapter: () => mocks.adapter,
}))

import { startSwitchBatch, cancelSwitchBatch } from './v2SwitchBatch'

const request = {
  request_id:'a'.repeat(32),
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
    items: request.targets.map((target, index) => ({
      ...target, status: 'observed' as const, task_id: String(index + 101), session_id: String(index + 201),
      fact_count: index + 1, raw_receipt_sha256: `${index + 1}`.repeat(64).slice(0, 64),
    })),
  })

  const result = await startSwitchBatch(request)

  expect(mocks.start).toHaveBeenCalledExactlyOnceWith(request)
  expect(result.status).toBe('partial')
  expect(result.items).toHaveLength(2)
  expect(result.items.map(item => [item.task_id, item.session_id])).toEqual([['101', '201'], ['102', '202']])
})

it('rejects malformed task or session identities from the Electron bridge', async () => {
  mocks.start.mockResolvedValue({
    status: 'completed',
    items: [{ ...request.targets[0], status: 'observed' as const, task_id: {}, session_id: '201' }],
  })

  await expect(startSwitchBatch(request)).rejects.toThrow('交换机批量采集返回无效结果')
})

it('rejects observed results without durable Facts and Raw evidence', async () => {
  mocks.start.mockResolvedValue({
    status: 'completed',
    items: [{ ...request.targets[0], status: 'observed' as const, task_id: '201', session_id: '301' }],
  })

  await expect(startSwitchBatch(request)).rejects.toThrow('交换机批量采集返回无效结果')
})

it('rejects evidence returned for a target outside the submitted switch scope', async () => {
  mocks.start.mockResolvedValue({
    status: 'completed',
    items: [{ ...request.targets[0], device_id: '99', status: 'observed' as const,
      task_id: '201', session_id: '301', fact_count: 1, raw_receipt_sha256: 'a'.repeat(64) }],
  })

  await expect(startSwitchBatch(request)).rejects.toThrow('交换机批量采集返回无效结果')
})

it('preserves an operator cancellation returned by the desktop bridge', async () => {
  mocks.start.mockResolvedValue({ status: 'cancelled', items: [] })

  await expect(startSwitchBatch(request)).resolves.toMatchObject({ status: 'cancelled', items: [] })
})

it('does not invent a batch when the Electron bridge is absent', async () => {
  mocks.adapter = {}
  await expect(startSwitchBatch(request)).rejects.toThrow('当前桌面未提供正式交换机批量采集入口')
})

it('stops only the exact request and rejects invalid skipped evidence',async()=>{
  const cancel=vi.fn().mockResolvedValue({status:'requested'})
  mocks.adapter={startV2SwitchBatch:mocks.start,cancelV2SwitchBatch:cancel}
  expect(await cancelSwitchBatch(request.request_id)).toEqual({status:'requested'})
  expect(cancel).toHaveBeenCalledExactlyOnceWith(request.request_id)
  await expect(cancelSwitchBatch('wrong')).rejects.toThrow('停止范围无效')
  mocks.start.mockResolvedValueOnce({status:'cancelled',items:[{...request.targets[0],status:'not_submitted',task_id:'101'}]})
  await expect(startSwitchBatch(request)).rejects.toThrow('无效结果')
  mocks.start.mockResolvedValueOnce({status:'cancelled',items:[{...request.targets[0],status:'not_submitted'}]})
  await expect(startSwitchBatch(request)).resolves.toMatchObject({items:[{status:'not_submitted'}]})
})
