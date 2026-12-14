import { afterEach, describe, expect, it, vi } from 'vitest'
import { SingleFlightPoller } from './singleFlightPoller'

afterEach(() => vi.useRealTimers())

describe('SingleFlightPoller', () => {
  it('waits for a request to finish before scheduling the next poll', async () => {
    vi.useFakeTimers()
    let release: (() => void) | undefined
    const poll = vi.fn(() => new Promise<void>((resolve) => { release = resolve }))
    const scheduler = new SingleFlightPoller(poll, 1_000)

    scheduler.start(0)
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(5_000)
    expect(poll).toHaveBeenCalledTimes(1)

    release?.()
    await vi.advanceTimersByTimeAsync(999)
    expect(poll).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(poll).toHaveBeenCalledTimes(2)
    scheduler.stop()
  })

  it('keeps repeated start idempotent and resumes one chain after pause', async () => {
    vi.useFakeTimers()
    const poll = vi.fn(async () => undefined)
    const scheduler = new SingleFlightPoller(poll, 1_000)

    scheduler.start(0)
    scheduler.start(0)
    await vi.advanceTimersByTimeAsync(0)
    expect(poll).toHaveBeenCalledTimes(1)
    scheduler.pause()
    scheduler.pause()
    await vi.advanceTimersByTimeAsync(5_000)
    expect(poll).toHaveBeenCalledTimes(1)

    scheduler.resume()
    scheduler.resume()
    await vi.advanceTimersByTimeAsync(0)
    expect(poll).toHaveBeenCalledTimes(2)
    scheduler.stop()
    await vi.advanceTimersByTimeAsync(5_000)
    expect(poll).toHaveBeenCalledTimes(2)
  })

  it('aborts an active request and ignores its completion after stop', async () => {
    vi.useFakeTimers()
    let signal: AbortSignal | undefined
    let release: (() => void) | undefined
    const poll = vi.fn((requestSignal: AbortSignal) => new Promise<void>((resolve) => {
      signal = requestSignal
      release = resolve
    }))
    const scheduler = new SingleFlightPoller(poll, 1_000)

    scheduler.start(0)
    await vi.advanceTimersByTimeAsync(0)
    scheduler.stop()
    expect(signal?.aborted).toBe(true)
    release?.()
    await vi.advanceTimersByTimeAsync(5_000)
    expect(poll).toHaveBeenCalledTimes(1)
  })

  it('does not let a delayed stopped task interfere with a restarted task', async () => {
    vi.useFakeTimers()
    const releases: Array<(error?: Error) => void> = []
    const signals: AbortSignal[] = []
    const onError = vi.fn()
    const poll = vi.fn((signal: AbortSignal) => new Promise<void>((resolve, reject) => {
      signals.push(signal)
      releases.push((error) => error ? reject(error) : resolve())
    }))
    const scheduler = new SingleFlightPoller(poll, 1_000, onError)

    scheduler.start(0)
    await vi.advanceTimersByTimeAsync(0)
    scheduler.stop()
    scheduler.start(0)
    await vi.advanceTimersByTimeAsync(0)
    expect(poll).toHaveBeenCalledTimes(2)
    expect(signals[0].aborted).toBe(true)
    expect(signals[1].aborted).toBe(false)

    releases[0](new Error('old task failed late'))
    await vi.advanceTimersByTimeAsync(1_000)
    expect(onError).not.toHaveBeenCalled()
    expect(poll).toHaveBeenCalledTimes(2)

    releases[1]()
    await vi.advanceTimersByTimeAsync(1_000)
    expect(poll).toHaveBeenCalledTimes(3)
    scheduler.stop()
  })

  it('does not restart a paused in-flight poll until resume', async () => {
    vi.useFakeTimers()
    let release: (() => void) | undefined
    let signal: AbortSignal | undefined
    const poll = vi.fn((requestSignal: AbortSignal) => new Promise<void>((resolve) => {
      signal = requestSignal
      release = resolve
    }))
    const scheduler = new SingleFlightPoller(poll, 1_000)

    scheduler.start(0)
    await vi.advanceTimersByTimeAsync(0)
    scheduler.pause()
    expect(signal?.aborted).toBe(true)
    release?.()
    await vi.advanceTimersByTimeAsync(5_000)
    expect(poll).toHaveBeenCalledTimes(1)

    scheduler.resume()
    await vi.advanceTimersByTimeAsync(0)
    expect(poll).toHaveBeenCalledTimes(2)
    scheduler.stop()
  })

  it('reports a rejected poll and schedules one retry', async () => {
    vi.useFakeTimers()
    const onError = vi.fn()
    const poll = vi.fn().mockRejectedValueOnce(new Error('temporary failure')).mockResolvedValue(undefined)
    const scheduler = new SingleFlightPoller(poll, 1_000, onError)

    scheduler.start(0)
    await vi.advanceTimersByTimeAsync(0)
    expect(onError).toHaveBeenCalledOnce()
    expect(poll).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1_000)
    expect(poll).toHaveBeenCalledTimes(2)
    scheduler.stop()
  })
})
