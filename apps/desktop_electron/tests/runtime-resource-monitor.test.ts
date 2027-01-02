import { describe, expect, it, vi } from 'vitest'

import { RuntimeResourceMonitor, type RuntimeResourceMonitorOptions } from '../src/main/runtime-resource-monitor'

describe('RuntimeResourceMonitor', () => {
  it('logs a bounded process and Electron metric sample and stops its timer', () => {
    const logs: Array<[string, string | undefined]> = []
    const clear = vi.fn()
    let callback: (() => void) | undefined
    const monitor = new RuntimeResourceMonitor({
      logger: (event, detail) => logs.push([event, detail]),
      appMetrics: () => [{ type: 'Browser', pid: 42, memory: { workingSetSize: 10, peakWorkingSetSize: 12 }, cpu: { percentCPUUsage: 3.5 } }],
      memoryUsage: () => ({ rss: 100, heapTotal: 80, heapUsed: 60, external: 40, arrayBuffers: 20 }),
      cpuUsage: () => ({ user: 7, system: 8 }),
      now: () => Date.parse('2026-12-23T00:00:00.000Z'),
      setInterval: ((fn: () => void) => {
        callback = fn
        return 1 as unknown as NodeJS.Timeout
      }) as RuntimeResourceMonitorOptions['setInterval'],
      clearInterval: clear,
      intervalMs: 1_000,
    })

    monitor.start()
    callback?.()
    monitor.stop()

    expect(logs).toHaveLength(2)
    expect(logs[0]?.[0]).toBe('ELECTRON_RESOURCE_SAMPLE')
    expect(JSON.parse(logs[0]?.[1] ?? '')).toMatchObject({
      process: { rss_bytes: 100, heap_used_bytes: 60, cpu_user_us: 7, cpu_system_us: 8 },
      app_metrics: [{ pid: 42, working_set_bytes: 10 * 1024, cpu_percent: 3.5 }],
      app_metrics_count: 1,
    })
    expect(clear).toHaveBeenCalledOnce()
  })

  it('does not create duplicate timers when started repeatedly', () => {
    const setInterval = vi.fn((() => 1 as unknown as NodeJS.Timeout) as RuntimeResourceMonitorOptions['setInterval'])
    const monitor = new RuntimeResourceMonitor({
      logger: () => undefined,
      appMetrics: () => [],
      setInterval,
      intervalMs: 1_000,
    })

    monitor.start()
    monitor.start()

    expect(setInterval).toHaveBeenCalledOnce()
    monitor.stop()
  })

  it('keeps the timer alive when a Windows child metric is temporarily unavailable', () => {
    const logs: Array<[string, string | undefined]> = []
    const clear = vi.fn()
    let callback: (() => void) | undefined
    const monitor = new RuntimeResourceMonitor({
      logger: (event, detail) => logs.push([event, detail]),
      appMetrics: () => { throw new Error('child already exited') },
      setInterval: ((fn: () => void) => {
        callback = fn
        return 1 as unknown as NodeJS.Timeout
      }) as RuntimeResourceMonitorOptions['setInterval'],
      clearInterval: clear,
      intervalMs: 1_000,
    })

    monitor.start()
    callback?.()
    monitor.stop()

    expect(logs).toEqual([
      ['ELECTRON_RESOURCE_SAMPLE_FAILED', 'reason=sample_unavailable'],
      ['ELECTRON_RESOURCE_SAMPLE_FAILED', 'reason=sample_unavailable'],
    ])
    expect(clear).toHaveBeenCalledOnce()
  })
})
