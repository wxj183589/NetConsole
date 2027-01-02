import type { OwnedPersistentCatalog } from './persistent-catalog-launch.mjs'

type Prepare = NonNullable<OwnedPersistentCatalog['prepareCopyRecovery']>
type Prepared = Exclude<Awaited<ReturnType<Prepare>>, string>

export function runCopyRecovery(options: {
  prepare: Prepare
  isCurrent: () => boolean
  choose: (kind: 'source' | 'manifest' | 'destination') => Promise<string | undefined>
  confirm: (prepared: Prepared) => Promise<boolean>
  report: (message: { type: 'info' | 'warning'; message: string; detail?: string }) => Promise<unknown>
}): Promise<'saved' | 'exists' | 'failed' | 'unconfirmed' | 'cancelled'>

type PrepareStoppedCopy = NonNullable<OwnedPersistentCatalog['prepareSelectedStoppedCopy']>
type PreparedStoppedCopy = Exclude<Awaited<ReturnType<PrepareStoppedCopy>>, string>

export function runSelectedStoppedCopy(options: {
  prepare: PrepareStoppedCopy
  isCurrent: () => boolean
  isWindowAlive: () => boolean
  choose: () => Promise<string | undefined>
  confirm: (prepared: PreparedStoppedCopy) => Promise<boolean>
  report: (message: { type: 'info' | 'warning'; message: string; detail?: string }) => Promise<unknown>
  getBackendStatus: OwnedPersistentCatalog['getBackendStatus']
  closeWindow: () => void
}): Promise<'saved' | 'exists' | 'failed' | 'unconfirmed' | 'cancelled'>
