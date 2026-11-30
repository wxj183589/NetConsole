import { describe, expect, it, vi } from 'vitest'

import { DailyRestartSchedule, DEFAULT_DAILY_RESTART, nextLocalRestart } from '../src/main/daily-restart'
import { validateDailyRestartSettings } from '../src/shared/validation'

describe('daily desktop restart', () => {
  it('uses local dates across midnight and month rollover', () => {
    expect(nextLocalRestart(new Date(2026, 10, 30, 3, 59), '04:00')).toEqual(new Date(2026, 10, 30, 4))
    expect(nextLocalRestart(new Date(2026, 10, 30, 4), '04:00')).toEqual(new Date(2026, 11, 1, 4))
  })

  it('preserves a deferred occurrence, prevents duplicate attempts and skips missed days after success', async () => {
    let now = new Date(2026, 10, 30, 3, 59)
    const schedule = new DailyRestartSchedule(DEFAULT_DAILY_RESTART, () => now)
    const defer = vi.fn(async () => false)
    await schedule.tick(defer)
    expect(defer).not.toHaveBeenCalled()

    now = new Date(2026, 10, 30, 4, 1)
    await Promise.all([schedule.tick(defer), schedule.tick(defer)])
    expect(defer).toHaveBeenCalledExactlyOnceWith(new Date(2026, 10, 30, 4))
    expect(schedule.state().pending).toBe(true)

    now = new Date(2026, 11, 1, 5)
    await schedule.tick(async () => true)
    expect(schedule.state()).toMatchObject({
      pending: false, nextRestartAt: new Date(2026, 11, 2, 4).toISOString(),
    })
    schedule.configure({ enabled: false, time: '04:00' })
    expect(schedule.state().nextRestartAt).toBeNull()
  })

  it('rejects invalid times and unknown fields', () => {
    expect(validateDailyRestartSettings({ enabled: true, time: '23:59' })).toEqual({ enabled: true, time: '23:59' })
    expect(() => validateDailyRestartSettings({ enabled: true, time: '24:00' })).toThrow()
    expect(() => validateDailyRestartSettings({ enabled: true, time: '04:00', path: 'other' })).toThrow()
  })
})
