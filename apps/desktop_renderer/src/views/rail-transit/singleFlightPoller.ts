export class SingleFlightPoller {
  private timer: ReturnType<typeof setTimeout> | null = null
  private request: AbortController | null = null
  private generation = 0
  private running = false
  private paused = false

  constructor(
    private readonly poll: (signal: AbortSignal) => Promise<void>,
    private readonly intervalMs = 10_000,
    private readonly onError: (error: unknown) => void = () => undefined,
  ) {}

  start(delayMs = this.intervalMs): void {
    if (this.running) return
    this.running = true
    this.paused = false
    const generation = ++this.generation
    this.schedule(generation, delayMs)
  }

  pause(): void {
    if (!this.running || this.paused) return
    this.paused = true
    this.generation += 1
    this.clearTimer()
    this.request?.abort()
    this.request = null
  }

  resume(): void {
    if (!this.running || !this.paused) return
    this.paused = false
    const generation = ++this.generation
    void this.run(generation)
  }

  stop(): void {
    this.running = false
    this.paused = false
    this.generation += 1
    this.clearTimer()
    this.request?.abort()
    this.request = null
  }

  private schedule(generation: number, delayMs: number): void {
    if (!this.isCurrent(generation)) return
    this.clearTimer()
    this.timer = setTimeout(() => {
      this.timer = null
      void this.run(generation)
    }, Math.max(0, delayMs))
  }

  private async run(generation: number): Promise<void> {
    if (!this.isCurrent(generation) || this.request) return
    const controller = new AbortController()
    this.request = controller
    try {
      await this.poll(controller.signal)
    } catch (error) {
      if (!controller.signal.aborted) this.onError(error)
    } finally {
      if (this.request === controller) this.request = null
      if (this.isCurrent(generation)) this.schedule(generation, this.intervalMs)
    }
  }

  private isCurrent(generation: number): boolean {
    return this.running && !this.paused && this.generation === generation
  }

  private clearTimer(): void {
    if (this.timer === null) return
    clearTimeout(this.timer)
    this.timer = null
  }
}
