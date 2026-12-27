import { describe, expect, it } from 'vitest'
import { assertFitApOpticalPage } from './v2FitApOpticalScope'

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
