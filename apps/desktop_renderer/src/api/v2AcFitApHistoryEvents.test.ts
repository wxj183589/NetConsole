import { describe, expect, it, vi } from 'vitest'
import { getAcFitApHistoryEventPage } from './v2AcFitApHistoryEvents'

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }))
vi.mock('./client', () => mocks)

const target = { siteId: '9007199254740993', launchId: 'a'.repeat(32), acId: '9007199254740994', addressId: '9007199254740995' }
const basePage = {
  model: 'netconsole-v2-ac-fit-ap-history-events', schema_version: 1, site_id: target.siteId, launch_id: target.launchId,
  ac_id: target.acId, address_id: target.addressId, from_ns: '1000000000', before_ns: '2000000000',
  coverage: 'COMMITTED_COMPLETE_AC_RESOURCE_FACTS_WITH_RAW_RECEIPTS',
  projection: 'EXPLICIT_APID_STATE_CHANGES_ONLY_ABSENCE_IS_NOT_OFFLINE', scanned_snapshots: 2,
  events: [], unresolved: [{ task_id: '9007199254740996', apid: '9007199254740997', reason: 'SOURCE_GENERATION_OR_TARGET_CHANGED' }],
  has_more: true, next_cursor: { observed_at_ns: '1500000000', task_id: '9007199254740998' },
}

describe('AC FIT-AP history event API', () => {
  it('keeps integer target, fixed time window, cursor, and unresolved evidence', async () => {
    mocks.apiRequest.mockResolvedValue(basePage)
    await expect(getAcFitApHistoryEventPage(target, { fromNs: '1000000000', beforeNs: '2000000000', after: { observed_at_ns: '1200000000', task_id: '9007199254740995' } })).resolves.toEqual(basePage)
    const [url, options] = mocks.apiRequest.mock.calls[0]!
    expect(url).toContain(`site_id=${target.siteId}`)
    expect(url).toContain('after_ns=1200000000')
    expect(url).toContain('after_task_id=9007199254740995')
    expect(options.coalesce).toBe(false)
  })

  it('rejects malformed unresolved rows and non-advancing cursors', async () => {
    mocks.apiRequest.mockResolvedValue({ ...basePage, unresolved: [{ task_id: '9007199254740996', reason: '' }] })
    await expect(getAcFitApHistoryEventPage(target, { fromNs: '1000000000', beforeNs: '2000000000' })).rejects.toThrow('历史未确认记录无效')
    mocks.apiRequest.mockResolvedValue({ ...basePage, unresolved: [], next_cursor: { observed_at_ns: '1200000000', task_id: '9007199254740996' } })
    await expect(getAcFitApHistoryEventPage(target, { fromNs: '1000000000', beforeNs: '2000000000', after: { observed_at_ns: '1200000000', task_id: '9007199254740996' } })).rejects.toThrow('历史事件游标无效')
  })
})
