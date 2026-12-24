import { describe, expect, it } from 'vitest'
import { assertFitApResourceCurrent, fitApResourceCurrentPath } from './v2FitApResources'

const scope = { siteId: '41', launchId: 'a'.repeat(32), acId: '43', addressId: '44' }

describe('v2 AC FIT-AP resources', () => {
  it('builds an exact integer read path', () => {
    expect(fitApResourceCurrentPath(scope)).toBe(
      '/api/v2/integer/catalog/ac-fit-ap-resources?site_id=41&requested_launch_id=' + 'a'.repeat(32) + '&ac_id=43&address_id=44&limit=1000',
    )
  })

  it('accepts an observed snapshot and rejects invented absent metadata', () => {
    expect(() => assertFitApResourceCurrent(scope, {
      site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44,
      status: 'observed', source_id: '45', generation_id: '46', observed_at_ns: '47', evidence: 'b'.repeat(64),
      items: [{ ap_name: 'AP-01' }], total_count: 1, reported_states:{running:0,offline:0,other_known:0,unknown:1}, next_cursor: null,
    })).not.toThrow()
    expect(() => assertFitApResourceCurrent(scope, {
      site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44,
      status: 'absent', source_id: '45', generation_id: null, observed_at_ns: null, evidence: null, items: [], total_count: 0, reported_states:null, next_cursor: null,
    })).toThrow()
  })
})

it('enforces honest totals, exact cursor continuity and refuses silent truncation', () => {
  const proof = 'c'.repeat(64)
  const first = {
    site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44,
    status: 'observed' as const, source_id: '45', generation_id: '46', observed_at_ns: '47', evidence: 'b'.repeat(64),
    items: [{ ap_name: 'AP-01' }], total_count: 3, reported_states:{running:1,offline:1,other_known:0,unknown:1}, next_cursor: `${proof}:1`,
  }
  expect(() => assertFitApResourceCurrent(scope, first)).not.toThrow()
  expect(() => assertFitApResourceCurrent(scope, {...first,reported_states:null})).toThrow()
  expect(() => assertFitApResourceCurrent(scope, {...first,reported_states:{running:2,offline:1,other_known:0,unknown:1}})).toThrow()
  expect(() => assertFitApResourceCurrent(scope, {...first,reported_states:{running:-1,offline:3,other_known:0,unknown:1}})).toThrow()
  expect(fitApResourceCurrentPath(scope, first.next_cursor)).toContain(`cursor=${proof}%3A1`)
  expect(() => assertFitApResourceCurrent(scope, { ...first, next_cursor: null })).toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...first, total_count: 0 })).toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...first, next_cursor: `${proof}:2` })).toThrow()
  const second = { ...first, items: [{ ap_name: 'AP-02' }], next_cursor: `${proof}:2` }
  expect(() => assertFitApResourceCurrent(scope, second, first.next_cursor)).not.toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...second, next_cursor: `${'d'.repeat(64)}:2` }, first.next_cursor)).toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...second, next_cursor: null }, first.next_cursor)).toThrow()
  expect(() => assertFitApResourceCurrent(scope, { ...second, next_cursor: null }, second.next_cursor)).not.toThrow()
})
