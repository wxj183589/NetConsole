import { describe, expect, it } from 'vitest'
import { assertFitApOpticalPage, assertLocalOpticalHistoryPage } from './v2FitApOpticalScope'

const scope = { siteId: '9007199254740993', launchId: 'a'.repeat(32), fitApId: 9, addressId: 12 }
const item = { interface: 'GE1/0/1', ac_id: 1, source_id: 2, generation_id: 3, observed_at_ns: '100', rx_dbm: -12.5, tx_dbm: null, module_status: 'present', optical_status: 'normal' }

describe('assertFitApOpticalPage', () => {
  it('rejects non-finite optical levels and malformed observation timestamps', () => {
    expect(() => assertFitApOpticalPage(scope, { site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: 9, address_id: 12, next_cursor: null, items: [{ ...item, rx_dbm: Number.NaN }] })).toThrow()
    expect(() => assertFitApOpticalPage(scope, { site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: 9, address_id: 12, next_cursor: null, items: [{ ...item, observed_at_ns: '100.5' }] })).toThrow()
  })

  it('accepts null levels and integer nanosecond timestamps', () => {
    expect(() => assertFitApOpticalPage(scope, { site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: 9, address_id: 12, next_cursor: 'GE1/0/1', items: [item] })).not.toThrow()
  })
})

const target = { site_id: scope.siteId, launch_id: scope.launchId, fit_ap_id: 9, address_id: 12, next_cursor: null }

it('preserves exact observed AC, source and generation identities', () => {
  const row = { ...item, ac_id: '9007199254740993' }
  expect(() => assertFitApOpticalPage(scope, { ...target, items: [row] })).not.toThrow()
  for (const invalid of [{ ac_id: 0 }, { ac_id: 2 ** 53 }, { source_id: '01' }, { generation_id: -1 }]) {
    expect(() => assertFitApOpticalPage(scope, { ...target, items: [{ ...row, ...invalid }] })).toThrow()
  }
})

it('rejects a repeated task across completion times or the cursor while allowing role and AC changes', () => {
  const range = { fromNs: '100', beforeNs: '200' }
  const row = {
    task_id: 7, session_id: 8, ac_id: 9, source_id: 2, generation_id: 3,
    captured_at_ns: '110', completed_at_ns: '120', role: 'PRIMARY' as const, address: '192.0.2.1',
    raw_receipt_sha256: 'a'.repeat(64), observations: [item],
  }
  const next = { ...row, task_id: '8', completed_at_ns: '130', role: 'BACKUP' as const, ac_id: 10 }
  const page = { ...target, from_ns: '100', before_ns: '200', scanned_count: 2,
    evidence: 'LOCAL_RAW_RECEIPT_REPARSED_AND_TASK_INDEX' as const, items: [row, next] }
  expect(() => assertLocalOpticalHistoryPage(scope, range, page)).not.toThrow()
  const duplicate = { ...next, task_id: '7' }
  expect(() => assertLocalOpticalHistoryPage(scope, range, { ...page, items: [row, duplicate] })).toThrow()
  const cursor = { observed_at_ns: '120', task_id: 7 }
  expect(() => assertLocalOpticalHistoryPage(scope, { ...range, cursor }, { ...page, items: [duplicate] })).toThrow()
})
