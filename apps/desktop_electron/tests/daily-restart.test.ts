import { describe, expect, it, vi } from 'vitest'

import { DailyRestartSchedule, DEFAULT_DAILY_RESTART, nextLocalRestart, readDailyRestartResult } from '../src/main/daily-restart'
import { validateDailyRestartSettings, validateUiPreferenceKey } from '../src/shared/validation'

describe('daily desktop restart', () => {
  it('uses local dates across midnight and month rollover', () => {
    expect(nextLocalRestart(new Date(2026, 10, 30, 3, 59), '04:00')).toEqual(new Date(2026, 10, 30, 4))
    expect(nextLocalRestart(new Date(2026, 10, 30, 4), '04:00')).toEqual(new Date(2026, 11, 1, 4))
  })

  it('defaults off at 03:00 and cancels a pending occurrence when disabled', async () => {
    let now = new Date(2026, 10, 30, 2, 59)
    const schedule = new DailyRestartSchedule(DEFAULT_DAILY_RESTART, () => now)
    const attempt = vi.fn(async () => false)
    const skip = vi.fn(async () => undefined)
    expect(schedule.state()).toMatchObject({ enabled: false, time: '03:00', nextRestartAt: null })

    schedule.configure({ enabled: true, time: '03:00' })
    now = new Date(2026, 10, 30, 3, 1)
    await schedule.tick(attempt, skip)
    expect(schedule.state().pending).toBe(true)

    schedule.configure({ enabled: false, time: '03:00' })
    await schedule.tick(attempt, skip)
    expect(attempt).toHaveBeenCalledOnce()
    expect(skip).not.toHaveBeenCalled()
    expect(schedule.state()).toMatchObject({ pending: false, nextRestartAt: null })
  })

  it('defers busy work within the window and prevents duplicate attempts', async () => {
    let now = new Date(2026, 10, 30, 2, 59)
    const schedule = new DailyRestartSchedule({ enabled: true, time: '03:00' }, () => now)
    const attempt = vi.fn(async () => false)
    const skip = vi.fn(async () => undefined)
    await schedule.tick(attempt, skip)
    expect(attempt).not.toHaveBeenCalled()

    now = new Date(2026, 10, 30, 3)
    await Promise.all([schedule.tick(attempt, skip), schedule.tick(attempt, skip)])
    expect(attempt).toHaveBeenCalledExactlyOnceWith(new Date(2026, 10, 30, 3))
    expect(schedule.state().pending).toBe(true)

    now = new Date(2026, 10, 30, 3, 29)
    await schedule.tick(async () => true, skip)
    expect(skip).not.toHaveBeenCalled()
    expect(schedule.state()).toMatchObject({
      pending: false, nextRestartAt: new Date(2026, 11, 1, 3).toISOString(),
    })
  })

  it.each([new Date(2026, 10, 30, 3, 30), new Date(2026, 10, 30, 11)])(
    'skips the expired or missed maintenance window at %s',
    async now => {
      let clock = new Date(2026, 10, 30, 2, 59)
      const schedule = new DailyRestartSchedule({ enabled: true, time: '03:00' }, () => clock)
      const attempt = vi.fn(async () => false)
      const skip = vi.fn(async () => undefined)
      clock = now
      await Promise.all([schedule.tick(attempt, skip), schedule.tick(attempt, skip)])
      expect(attempt).not.toHaveBeenCalled()
      expect(skip).toHaveBeenCalledExactlyOnceWith(new Date(2026, 10, 30, 3))
      expect(schedule.state()).toMatchObject({
        nextRestartAt: new Date(2026, 11, 1, 3).toISOString(), pending: false,
      })
    },
  )

  it('validates restart history and denies its generic preference IPC', () => {
    const result = { at: '2026-11-29T19:00:00.000Z', outcome: 'recovered' }
    expect(readDailyRestartResult(result)).toEqual(result)
    expect(readDailyRestartResult({ ...result, at: 'yesterday' })).toBeNull()
    expect(readDailyRestartResult({ ...result, outcome: 'running' })).toBeNull()
    expect(() => validateUiPreferenceKey('desktop.daily-restart-result')).toThrow()
  })

  it('rejects invalid times and unknown fields', () => {
    expect(validateDailyRestartSettings({ enabled: true, time: '23:59' })).toEqual({ enabled: true, time: '23:59' })
    expect(() => validateDailyRestartSettings({ enabled: true, time: '24:00' })).toThrow()
    expect(() => validateDailyRestartSettings({ enabled: true, time: '04:00', path: 'other' })).toThrow()
  })
})
