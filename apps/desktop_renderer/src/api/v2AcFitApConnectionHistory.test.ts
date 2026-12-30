import { describe, expect, it, vi } from 'vitest'
import { apiRequest } from './client'
import { getAcFitApConnectionHistoryPage, type AcFitApConnectionHistoryPage } from './v2AcFitApConnectionHistory'

vi.mock('./client', () => ({ apiRequest: vi.fn() }))

const target = {
  siteId: '1', launchId: 'a'.repeat(32), acId: '2', addressId: '3', role: 'PRIMARY' as const,
  address: '192.0.2.13', apMac: '001122334455',
}
const row = {
  task_id: '10', session_id: '11', observed_at_ns: '1000', reason: null,
  raw_receipt_sha256: 'a'.repeat(64), fact_count: 1,
  record: { ap_name: 'AP-01', apid: '7', state: 'Run', ip: '192.0.2.41', device_time: '12-28 15:00:01' },
}
const page = (overrides: Partial<AcFitApConnectionHistoryPage> = {}): AcFitApConnectionHistoryPage => ({
  site_id: 1, launch_id: target.launchId, ac_id: 2, address_id: 3, role: 'PRIMARY', address: target.address,
  ap_mac: target.apMac, from_ns: '0', before_ns: '100000', observations: [row], next_cursor: null, ...overrides,
})

describe('AC FIT-AP connection history API', () => {
  it('requests a bounded backend page and accepts a stable continuation cursor', async () => {
    vi.mocked(apiRequest).mockReset().mockResolvedValue(page({
      next_cursor: { observed_at_ns: row.observed_at_ns, task_id: 10 },
    }))
    const result = await getAcFitApConnectionHistoryPage(target, {
      fromNs: '0', beforeNs: '100000', signal: new AbortController().signal,
    })
    expect(result.observations).toHaveLength(1)
    expect(String(vi.mocked(apiRequest).mock.calls[0]?.[0])).toContain('limit=16')

    vi.mocked(apiRequest).mockResolvedValue(page({ observations: [{ ...row, task_id: '12', observed_at_ns: '2000' }], next_cursor: null }))
    await getAcFitApConnectionHistoryPage(target, {
      fromNs: '0', beforeNs: '100000', after: { observed_at_ns: '1000', task_id: 10 }, signal: new AbortController().signal,
    })
    expect(String(vi.mocked(apiRequest).mock.calls[1]?.[0])).toContain('after_ns=1000')
    expect(String(vi.mocked(apiRequest).mock.calls[1]?.[0])).toContain('after_task_id=10')
  })

  it.each([42, '9223372036854775807'])('accepts verified FIT-AP ID %s without losing precision', async fit_ap_id => {
    const observation = { ...row, fit_ap_id }
    vi.mocked(apiRequest).mockResolvedValue(page({ observations: [observation] }))
    await expect(getAcFitApConnectionHistoryPage(target, {
      fromNs: '0', beforeNs: '100000', signal: new AbortController().signal,
    })).resolves.toMatchObject({ observations: [observation] })
  })

  it('preserves period zero only with a verified FIT-AP ID', async () => {
    const observation = { ...row, fit_ap_id: 42, fit_ap_assignment_period: '0' }
    const range = { fromNs: '0', beforeNs: '100000', signal: new AbortController().signal }
    vi.mocked(apiRequest).mockResolvedValueOnce(page({ observations: [observation] }))
    await expect(getAcFitApConnectionHistoryPage(target, range)).resolves.toMatchObject({ observations: [observation] })
    vi.mocked(apiRequest).mockResolvedValueOnce(page({ observations: [{ ...observation, fit_ap_id: undefined }] }))
    await expect(getAcFitApConnectionHistoryPage(target, range)).rejects.toThrow(/invalid evidence/)
  })

  it.each([null, 0, '42', 9007199254740992, '9223372036854775808'])('rejects invalid FIT-AP ID %s', async fit_ap_id => {
    vi.mocked(apiRequest).mockResolvedValue({ ...page(), observations: [{ ...row, fit_ap_id }] })
    await expect(getAcFitApConnectionHistoryPage(target, {
      fromNs: '0', beforeNs: '100000', signal: new AbortController().signal,
    })).rejects.toThrow(/invalid evidence/)
  })

  it('rejects a FIT-AP ID without a verified connection record', async () => {
    const observation = { ...row, fit_ap_id: 42, record: null, reason: 'CONNECTION_RECORD_ABSENT' }
    vi.mocked(apiRequest).mockResolvedValue(page({ observations: [observation] }))
    await expect(getAcFitApConnectionHistoryPage(target, {
      fromNs: '0', beforeNs: '100000', signal: new AbortController().signal,
    })).rejects.toThrow(/invalid evidence/)
  })

  it.each([
    'CONNECTION_RECORD_NOT_CAPTURED', 'CONNECTION_RECORD_UNAVAILABLE', 'CONNECTION_RECORD_ABSENT',
  ])('accepts exact AC Raw without a connection record for %s', async reason => {
    const observation = { ...row, record: null, reason }
    vi.mocked(apiRequest).mockResolvedValue(page({ observations: [observation] }))
    await expect(getAcFitApConnectionHistoryPage(target, {
      fromNs: '0', beforeNs: '100000', signal: new AbortController().signal,
    })).resolves.toMatchObject({ observations: [observation] })
  })

  it.each(['CONNECTION_RECORD_ABSENT', 'AP_IDENTITY_UNPROVEN'])(
    'accepts an observation without downloadable Raw for %s', async reason => {
      const observation = { ...row, record: null, reason, raw_receipt_sha256: null, fact_count: null }
      vi.mocked(apiRequest).mockResolvedValue(page({ observations: [observation] }))
      await expect(getAcFitApConnectionHistoryPage(target, {
        fromNs: '0', beforeNs: '100000', signal: new AbortController().signal,
      })).resolves.toMatchObject({ observations: [observation] })
    },
  )

  it.each([
    { observations: [{ ...row, record: null, reason: 'RAW_EVIDENCE_UNAVAILABLE' }] },
    { observations: [{ ...row, record: null, reason: 'AC_ENDPOINT_UNPROVEN' }] },
    { observations: [{ ...row, record: null, reason: 'AP_IDENTITY_UNPROVEN' }] },
    { observations: [{ ...row, record: null, reason: 'CONNECTION_RECORD_IDENTITY_UNPROVEN' }] },
    { observations: [{ ...row, record: null, reason: 'CONNECTION_RECORD_ABSENT', raw_receipt_sha256: null }] },
    { observations: [{ ...row, record: null, reason: 'CONNECTION_RECORD_ABSENT', fact_count: null }] },
    { observations: [{ ...row, record: null, reason: 'CONNECTION_RECORD_ABSENT', fact_count: 0 }] },
    { observations: [{ ...row, record: null, reason: 'CONNECTION_RECORD_ABSENT', raw_receipt_sha256: 'A'.repeat(64) }] },
    { observations: [{ ...row }, { ...row }] },
    { observations: [{ ...row, task_id: 'not-an-integer' }] },
    { next_cursor: { observed_at_ns: '2000', task_id: 12 } },
  ])('rejects a page with unstable ordering or cursor: %j', async override => {
    vi.mocked(apiRequest).mockReset().mockResolvedValue(page(override))
    await expect(getAcFitApConnectionHistoryPage(target, {
      fromNs: '0', beforeNs: '100000', signal: new AbortController().signal,
    })).rejects.toThrow(/AC connection history/)
  })
})
