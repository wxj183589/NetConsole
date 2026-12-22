import type { DesktopLogger } from './logger'

type ProcessMetric = {
  type?: string
  pid?: number
  memory?: { workingSetSize?: number; peakWorkingSetSize?: number }
  cpu?: { percentCPUUsage?: number }
}

export interface RuntimeResourceMonitorOptions {
  logger: DesktopLogger
  appMetrics: () => ProcessMetric[]
  memoryUsage?: () => NodeJS.MemoryUsage
  cpuUsage?: () => NodeJS.CpuUsage
  now?: () => number
  setInterval?: (handler: () => void, timeout: number) => NodeJS.Timeout
  clearInterval?: (timeout: NodeJS.Timeout) => void
  intervalMs?: number
}

/** Lightweight evidence sampler; it never enters the V2 business data path. */
export class RuntimeResourceMonitor {
  private readonly memoryUsage: () => NodeJS.MemoryUsage
  private readonly cpuUsage: () => NodeJS.CpuUsage
  private readonly now: () => number
  private readonly setInterval: (handler: () => void, timeout: number) => NodeJS.Timeout
  private readonly clearInterval: (timeout: NodeJS.Timeout) => void
  private readonly intervalMs: number
  private timer: ReturnType<typeof setInterval> | undefined

  constructor(private readonly options: RuntimeResourceMonitorOptions) {
    this.memoryUsage = options.memoryUsage ?? (() => process.memoryUsage())
    this.cpuUsage = options.cpuUsage ?? (() => process.cpuUsage())
    this.now = options.now ?? Date.now
    this.setInterval = options.setInterval ?? ((handler, timeout) => setInterval(handler, timeout))
    this.clearInterval = options.clearInterval ?? (timeout => clearInterval(timeout))
    this.intervalMs = options.intervalMs ?? 30_000
    if (!Number.isInteger(this.intervalMs) || this.intervalMs < 1_000) {
      throw new Error('Electron resource sample interval is invalid')
    }
  }

  start(): void {
    if (this.timer) return
    this.sample()
    this.timer = this.setInterval(() => this.sample(), this.intervalMs)
    this.timer.unref?.()
  }

  stop(): void {
    if (!this.timer) return
    this.clearInterval(this.timer)
    this.timer = undefined
  }

  private sample(): void {
    try {
      const memory = this.memoryUsage()
      const cpu = this.cpuUsage()
      const metrics = this.options.appMetrics().map(metric => ({
        ...(metric.type ? { type: metric.type } : {}),
        ...(Number.isInteger(metric.pid) ? { pid: metric.pid } : {}),
        working_set_bytes: Math.max(0, Number(metric.memory?.workingSetSize ?? 0)) * 1024,
        peak_working_set_bytes: Math.max(0, Number(metric.memory?.peakWorkingSetSize ?? 0)) * 1024,
        cpu_percent: Math.max(0, Number(metric.cpu?.percentCPUUsage ?? 0)),
      }))
      this.options.logger('ELECTRON_RESOURCE_SAMPLE', JSON.stringify({
        sampled_at: new Date(this.now()).toISOString(),
        uptime_ms: Math.round(process.uptime() * 1000),
        process: {
          rss_bytes: memory.rss,
          heap_used_bytes: memory.heapUsed,
          heap_total_bytes: memory.heapTotal,
          external_bytes: memory.external,
          array_buffers_bytes: memory.arrayBuffers,
          cpu_user_us: cpu.user,
          cpu_system_us: cpu.system,
        },
        app_metrics: metrics,
        app_metrics_count: metrics.length,
      }))
    } catch {
      // Resource telemetry must not take down Electron when a child exits during shutdown.
      this.options.logger('ELECTRON_RESOURCE_SAMPLE_FAILED', 'reason=sample_unavailable')
    }
  }
}
