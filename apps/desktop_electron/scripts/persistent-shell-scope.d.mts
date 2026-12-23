export function createPersistentShellScope<E extends { senderFrame?: { url: string } | null }>(
  window: { isDestroyed(): boolean; webContents: { mainFrame: unknown } },
  target: string,
  isTrusted: (event: E) => boolean,
): { bindRuntime(event: E): boolean; allowed(event: E): boolean }

export function createPersistentNativeCollectionScope(limit?: number): {
  busyForFile(): boolean
  reserve(deviceId: string): {
    attach(pending: Promise<unknown>): void
    captureStarted(): void
    finish(status: unknown): void
  }
  drainHttp(): Promise<void>
}
