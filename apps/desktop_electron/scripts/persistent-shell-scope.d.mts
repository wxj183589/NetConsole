import type { V2NativeCollectionResult } from '../src/shared/bridge'

export function createPersistentShellScope<E extends { senderFrame?: { url: string } | null }>(
  window: { isDestroyed(): boolean; webContents: { mainFrame: unknown } },
  target: string,
  isTrusted: (event: E) => boolean,
): { bindRuntime(event: E): boolean; allowed(event: E): boolean }

export function createPersistentNativeCollectionScope(limit?: number): {
  busyForFile(): boolean
  reserve(deviceId: string, context?: {operation: string; addressId: string; radio?: 1 | 2 | 3}): {
    attach(pending: Promise<unknown>): void
    bindPreparedRecovery(proveExit: () => Promise<boolean>): void
    captureStarted(proveExit?: () => Promise<boolean>): void
    finish(status: unknown, exactDrainConfirmed?:boolean): void
  }
  recover(deviceId: string, context: {operation: string; addressId: string; radio?: 1 | 2 | 3}): Promise<boolean>
  drainHttp(): Promise<void>
}

export function finishPersistentNativeCollection(
  admission: { finish(status: V2NativeCollectionResult['status']): void },
  pending: Promise<V2NativeCollectionResult>,
  reportUnconfirmed: boolean,
): Promise<V2NativeCollectionResult>
