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
