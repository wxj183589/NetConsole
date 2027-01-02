import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ start: vi.fn(), request:vi.fn(), adapter: {} as Record<string, unknown> }))
vi.mock('../platform/runtime', () => ({ getPlatformAdapter: () => mocks.adapter }))
vi.mock('./client',()=>({apiRequest:mocks.request}))

import { getOpticalBatch, getPriorOpticalBatchForTask, startOpticalBatch } from './v2OpticalBatch'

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

it('accepts independently confirmed failed Raw without claiming Facts, rejects malformed evidence',async()=>{
  const scope={siteId:'9',launchId:'c'.repeat(32)},batchId='d'.repeat(32)
  const item={...targets[0],name:'AP',state:'failed',reason:'native_exit_confirmed_after_prior_failure',
    task_id:'41',session_id:'42',fact_count:null,raw_receipt_sha256:'e'.repeat(64)}
  const group={site_id:scope.siteId,launch_id:scope.launchId,batch_id:batchId,status:'partial',items:[item]}
  mocks.request.mockResolvedValueOnce(group)
  await expect(getOpticalBatch(scope,undefined,batchId)).resolves.toEqual(group)
  for(const change of [{task_id:null},{fact_count:1},{raw_receipt_sha256:'invalid'}]){
    mocks.request.mockResolvedValueOnce({...group,items:[{...item,...change}]})
    await expect(getOpticalBatch(scope,undefined,batchId)).rejects.toThrow('AP 恢复原始证据无效')
  }
})

it('binds the prior optical batch to the exact task, original AP endpoint and unresolved state', async () => {
  const scope = { siteId: '9', launchId: 'c'.repeat(32) }
  const target = { taskId: 41, sessionId: 42, fitApId: targets[0].device_id,
    addressId: targets[0].address_id, role: targets[0].role }
  const item = { ...targets[0], name: null, state: 'drain_unconfirmed', reason: 'prior_launch_drain_unconfirmed',
    task_id: '41', session_id: '42', fact_count: null, raw_receipt_sha256: null }
  const batch = { site_id: scope.siteId, launch_id: scope.launchId, batch_id: 'd'.repeat(32),
    batch_launch_id: 'e'.repeat(32), status: 'drain_unconfirmed', selected_count: 2, items: [item] }
  const { signal } = new AbortController()
  mocks.request.mockResolvedValueOnce(batch)
  await expect(getPriorOpticalBatchForTask(scope, target, signal)).resolves.toEqual(batch)
  expect(mocks.request).toHaveBeenLastCalledWith(
    '/api/v2/integer/catalog/fit-ap-optical/batch/status?site_id=9&requested_launch_id=' + scope.launchId + '&task_id=41&session_id=42',
    { signal, coalesce: false },
  )
  for (const change of [{ session_id: '43' }, { device_id: targets[1].device_id }, { role: 'BACKUP' }, { fact_count: 1 }]) {
    mocks.request.mockResolvedValueOnce({ ...batch, items: [{ ...item, ...change }] })
    await expect(getPriorOpticalBatchForTask(scope, target, signal)).rejects.toThrow('历史批次证据与所选任务不一致')
  }
  for (const change of [{ batch_launch_id: scope.launchId }, { selected_count: 0 }, { status: 'partial' }]) {
    mocks.request.mockResolvedValueOnce({ ...batch, ...change })
    await expect(getPriorOpticalBatchForTask(scope, target, signal)).rejects.toThrow('历史批次证据与所选任务不一致')
  }
})
