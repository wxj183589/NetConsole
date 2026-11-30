import type { DailyRestartSettings, DailyRestartState } from '../shared/bridge'

export const DEFAULT_DAILY_RESTART: DailyRestartSettings = { enabled: true, time: '04:00' }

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

  state(): DailyRestartState {
    return {
      ...this.settings,
      nextRestartAt: this.next?.toISOString() ?? null,
      pending: this.pending,
    }
  }

  async tick(attempt: (plannedAt: Date) => Promise<boolean>): Promise<void> {
    const plannedAt = this.next
    if (!plannedAt || this.now() < plannedAt || this.inProgress) return
    this.pending = true
    this.inProgress = true
    try {
      const completed = await attempt(plannedAt)
      if (completed && this.next === plannedAt) this.configure(this.settings)
    } finally {
      this.inProgress = false
    }
  }
}
