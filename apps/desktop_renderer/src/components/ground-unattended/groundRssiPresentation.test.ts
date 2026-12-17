import { describe, expect, it } from 'vitest'
import { displayRssiMagnitude, formatDisplayRssi } from './groundRssiPresentation'

describe('ground RSSI presentation', () => {
  it('normalizes negative and positive device values for display without clipping or filling gaps', () => {
    expect(displayRssiMagnitude(-55)).toBe(55)
    expect(displayRssiMagnitude('55')).toBe(55)
    expect(displayRssiMagnitude(-130)).toBe(130)
    expect(displayRssiMagnitude(null)).toBeNull()
    expect(formatDisplayRssi(undefined)).toBe('无记录')
  })
})
