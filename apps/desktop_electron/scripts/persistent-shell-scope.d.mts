export function createPersistentShellScope<E extends { senderFrame?: { url: string } | null }>(
  window: { isDestroyed(): boolean; webContents: { mainFrame: unknown } },
  target: string,
  isTrusted: (event: E) => boolean,
): { bindRuntime(event: E): boolean; allowed(event: E): boolean }
