import { describe, expect, it } from 'vitest'
import { GroundDataAdapter, defaultHistoryV2Query } from './historyV2'
import { compareHistoryV2Parity, snapshotHistoryV2 } from './historyV2Parity'

describe('history V2 parity gate', () => {
  it('passes an identical isolated legacy/V2 snapshot', async () => {
    const result = await new GroundDataAdapter().query({ ...defaultHistoryV2Query('ground'), limit: 90 })
    expect(compareHistoryV2Parity(snapshotHistoryV2(result), snapshotHistoryV2(result))).toEqual({ status: 'PASS', differences: [] })
  })

  it('fails instead of overwriting when a value differs', async () => {
    const result = await new GroundDataAdapter().query({ ...defaultHistoryV2Query('ground'), limit: 90 })
    const legacy = snapshotHistoryV2(result)
    const v2 = snapshotHistoryV2(result)
    v2.points[0]!.value = (v2.points[0]!.value || 0) + 1
    expect(compareHistoryV2Parity(legacy, v2).status).toBe('FAIL')
  })
})
