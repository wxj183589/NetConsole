import type { DailyRestartResult, DailyRestartSettings, DailyRestartState } from '../shared/bridge'

export const DEFAULT_DAILY_RESTART: DailyRestartSettings = { enabled: false, time: '03:00' }
const restartWindowMs = 30 * 60_000

export function readDailyRestartResult(value: unknown): DailyRestartResult | null {
  if (!value || typeof value !== 'object' || !('at' in value) || !('outcome' in value)) return null
  const { at, outcome } = value
  if (typeof at !== 'string' || !Number.isFinite(Date.parse(at))) return null
  if (outcome !== 'recovered' && outcome !== 'failed' && outcome !== 'skipped') return null
  return { at, outcome }
}

export function nextLocalRestart(now: Date, time: string): Date {
  const [hour, minute] = time.split(':').map(Number)
  let next = new Date(now.getFullYear(), now.getMonth(), now.getDate(), hour, minute)
  if (next <= now) next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, hour, minute)
  return next
}

export class DailyRestartSchedule {
  private settings: DailyRestartSettings
  private next: Date | undefined
  private pending = false
  private inProgress = false

  constructor(settings: DailyRestartSettings, private readonly now = () => new Date()) {
    this.settings = settings
    this.configure(settings)
  }

  configure(settings: DailyRestartSettings): void {
    this.settings = settings
    this.pending = false
    this.next = settings.enabled ? nextLocalRestart(this.now(), settings.time) : undefined
  }

  state(lastResult: DailyRestartResult | null = null, restarting = false): DailyRestartState {
    return {
      ...this.settings,
      nextRestartAt: this.next?.toISOString() ?? null,
      pending: this.pending,
      restarting,
      lastResult,
    }
  }

  async tick(
    attempt: (plannedAt: Date) => Promise<boolean>,
    skip: (plannedAt: Date) => Promise<void>,
  ): Promise<void> {
    const plannedAt = this.next
    const now = this.now()
    if (!plannedAt || now < plannedAt || this.inProgress) return
    this.inProgress = true
    try {
      if (now.getTime() - plannedAt.getTime() >= restartWindowMs) {
        this.configure(this.settings)
        await skip(plannedAt)
        return
      }
      this.pending = true
      const completed = await attempt(plannedAt)
      if (completed && this.next === plannedAt) this.configure(this.settings)
    } finally {
      this.inProgress = false
    }
  }
}
