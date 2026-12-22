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
      items: [{ ap_name: 'AP-01' }],
    })).not.toThrow()
    expect(() => assertFitApResourceCurrent(scope, {
      site_id: 41, launch_id: scope.launchId, ac_id: 43, address_id: 44,
      status: 'absent', source_id: '45', generation_id: null, observed_at_ns: null, evidence: null, items: [],
    })).toThrow()
  })
})
