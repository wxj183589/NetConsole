import { describe, expect, it } from 'vitest'
import { formatRailActualChainage, formatRailChainage, formatRailChainageSource, formatRailDesignChainage } from './railChainage'

describe('rail chainage display', () => {
  it('rounds to the nearest metre with half-up ties and carries at kilometre boundaries', () => {
    expect(formatRailChainage(46681.968, { side: 'left' })).toBe('ZDK46+682')
    expect(formatRailChainage(46974.925, { side: 'left' })).toBe('ZDK46+975')
    expect(formatRailChainage(46999.5, { side: 'right' })).toBe('YDK47+000')
    expect(formatRailChainage(46999.49, { side: 'right' })).toBe('YDK46+999')
    expect(formatRailChainage(-999.5)).toBe('DK-1+000')
    expect(formatRailChainage(0)).toBe('DK0+000')
  })

  it('uses the supplied or proven source prefix before the physical side', () => {
    expect(formatRailDesignChainage({ side: 'left', mileage_m: 0, chainage_prefix: 'CRDK' })).toBe('CRDK0+000')
    expect(formatRailChainageSource('CRDK0+035.500')).toBe('CRDK0+036')
    expect(formatRailChainageSource('K28+401')).toBe('K28+401')
    expect(formatRailChainage(180, { prefix: 'CDXK', side: 'left' })).toBe('CDXK0+180')
    expect(formatRailChainageSource('125.5')).toBe('DK0+126')
    expect(formatRailChainage(125.5, { prefix: 'YAP', side: 'left' })).toBe('ZDK0+126')
    expect(formatRailActualChainage({
      valid: true, raw: 'CRDK0+123.500', normalized: 'K0+123', line_type: '', meters: 123.5, error: '',
    })).toBe('CRDK0+124')
  })

  it('keeps unconfigured and invalid numeric values empty', () => {
    for (const invalid of [null, undefined, NaN, Infinity]) expect(formatRailChainage(invalid)).toBe('')
    expect(formatRailChainageSource('待配置')).toBe('')
    expect(formatRailActualChainage({
      valid: false, raw: 'CRDK0+000', normalized: '', line_type: '', meters: 0, error: '',
    })).toBe('')
  })
})
