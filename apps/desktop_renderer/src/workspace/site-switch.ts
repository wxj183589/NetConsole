import {
  markSiteContextRollback,
  markSiteContextSwitching,
  setActiveSiteContext,
  siteContextFromRecord,
  type SiteContext,
} from '../stores/siteContext'

export const BEFORE_SITE_SWITCH_EVENT = 'netconsole:before-site-switch'
export const CURRENT_SITE_CHANGED_EVENT = 'netconsole:current-site-changed'
export const SITE_CONTEXT_CHANGED_EVENT = CURRENT_SITE_CHANGED_EVENT
export const LEGACY_SITE_CONTEXT_CHANGED_EVENT = 'netconsole:site-context-changed'
export const SITE_SWITCH_METADATA_EVENT = 'netconsole:site-switch-metadata'

export interface BeforeSiteSwitchDetail {
  targetSiteId: string
  waitUntil(promise: Promise<boolean>): void
}

export interface SiteContextChangedDetail extends SiteContext {}

const SITE_COMMIT_STORAGE_KEY = 'netconsole.site-context.committed'
let siteCommitGeneration = 0

function commitSiteContext(context: unknown, persist: boolean): SiteContext | null {
  siteCommitGeneration += 1
  const committed = context ? setActiveSiteContext(context) : null
  dispatchSiteContextChanged(committed)
  if (persist && committed && window.netconsoleDesktop) {
    try {
      localStorage.setItem(SITE_COMMIT_STORAGE_KEY, JSON.stringify(committed))
    } catch { /* The originating window has already been updated. */ }
  }
  return committed
}

export function notifySiteContextChanged(context?: unknown): void {
  commitSiteContext(context, true)
}

function dispatchSiteContextChanged(committed: SiteContext | null): void {
  window.dispatchEvent(new CustomEvent<SiteContextChangedDetail | undefined>(
    SITE_CONTEXT_CHANGED_EVENT,
    committed ? { detail: committed } : undefined,
  ))
}

export function observeDesktopSiteCommits(): () => void {
  const listener = (event: StorageEvent) => {
    if (event.key !== SITE_COMMIT_STORAGE_KEY || !event.newValue || event.storageArea !== localStorage) return
    let context: SiteContext | null
    try {
      context = siteContextFromRecord(JSON.parse(event.newValue))
    } catch {
      return
    }
    if (context) commitSiteContext(context, false)
  }
  window.addEventListener('storage', listener)
  return () => window.removeEventListener('storage', listener)
}

export class SiteSwitchCancelled extends Error {
  constructor() {
    super('SITE_SWITCH_CANCELLED')
    this.name = 'SiteSwitchCancelled'
  }
}

export async function notifyBeforeSiteSwitch(targetSiteId: string): Promise<boolean> {
  const deferredChecks: Promise<boolean>[] = []
  const event = new CustomEvent<BeforeSiteSwitchDetail>(BEFORE_SITE_SWITCH_EVENT, {
    detail: {
      targetSiteId,
      waitUntil: (promise) => { deferredChecks.push(Promise.resolve(promise)) },
    },
    cancelable: true,
  })
  if (!window.dispatchEvent(event)) return false
  return (await Promise.all(deferredChecks)).every(Boolean)
}

export interface SiteSwitchTarget {
  siteId: string
  displayName: string
}

export interface SiteSwitchMetadataDetail extends SiteSwitchTarget {
  state: 'loading' | 'rollback'
}

function notifySiteSwitchMetadata(target: SiteSwitchTarget, state: SiteSwitchMetadataDetail['state']): void {
  if (state === 'loading') markSiteContextSwitching()
  else markSiteContextRollback()
  window.dispatchEvent(new CustomEvent<SiteSwitchMetadataDetail>(SITE_SWITCH_METADATA_EVENT, {
    detail: { ...target, state },
  }))
}

export interface SiteSwitchCoordinator {
  isBlocked(): boolean
  confirm(target: SiteSwitchTarget): Promise<boolean>
  preflight(targetSiteId: string): Promise<void>
  prepareWorkspace(targetSiteId: string, settingsRouteFullPath: string): Promise<unknown>
  activate(targetSiteId: string): Promise<unknown>
  restart(targetSiteId: string): Promise<void>
  restoreWorkspace(checkpoint: unknown): Promise<void>
  refreshCurrentContext?(): Promise<unknown>
  refreshTraySiteState?(): Promise<void>
  onSwitchingChanged?(switching: boolean): void
}

export type SiteSwitchResult = 'completed' | 'cancelled' | 'blocked'

function siteSwitchStage(name: string, startedAt: number, targetSiteId: string): number {
  const now = performance.now()
  console.info('SITE_SWITCH_PROFILE', {
    target_site_id: targetSiteId,
    stage: name,
    duration_ms: Math.round((now - startedAt) * 100) / 100,
  })
  return now
}

/**
 * The Settings panel and a tray-originated request must share the same
 * confirmation, preflight, workspace snapshot, activation, and rollback path.
 */
export async function coordinateSiteSwitch(
  target: SiteSwitchTarget,
  coordinator: SiteSwitchCoordinator,
): Promise<SiteSwitchResult> {
  const request = () => coordinateSiteSwitchInOrder(target, coordinator)
  const queued = siteSwitchQueue.then(request, request)
  siteSwitchQueue = queued.then(() => undefined, () => undefined)
  return queued
}

let siteSwitchQueue: Promise<void> = Promise.resolve()

async function coordinateSiteSwitchInOrder(
  target: SiteSwitchTarget,
  coordinator: SiteSwitchCoordinator,
): Promise<SiteSwitchResult> {
  if (coordinator.isBlocked()) return 'blocked'
  if (!await coordinator.confirm(target)) return 'cancelled'
  const startedCommitGeneration = siteCommitGeneration

  let checkpoint: unknown
  let metadataPublished = false
  let stageStartedAt = performance.now()
  coordinator.onSwitchingChanged?.(true)
  try {
    notifySiteSwitchMetadata(target, 'loading')
    metadataPublished = true
    stageStartedAt = siteSwitchStage('metadata_visible', stageStartedAt, target.siteId)
    const focusQuery = new URLSearchParams({
      section: 'site-storage',
      site_focus: `site-switch-${Date.now()}`,
    })
    checkpoint = await coordinator.prepareWorkspace(
      target.siteId,
      `/storage-management?${focusQuery}`,
    )
    stageStartedAt = siteSwitchStage('metadata_workspace', stageStartedAt, target.siteId)
    await coordinator.preflight(target.siteId)
    stageStartedAt = siteSwitchStage('preflight', stageStartedAt, target.siteId)
    const activation = await coordinator.activate(target.siteId)
    stageStartedAt = siteSwitchStage('activate', stageStartedAt, target.siteId)
    const restartRequired = !(
      activation
      && typeof activation === 'object'
      && (activation as Record<string, unknown>).restart_required === false
    )
    if (restartRequired) {
      await coordinator.restart(target.siteId)
      siteSwitchStage('backend_handoff', stageStartedAt, target.siteId)
    } else {
      siteSwitchStage('runtime_rebind', stageStartedAt, target.siteId)
    }
    if (siteCommitGeneration !== startedCommitGeneration) throw new SiteSwitchCancelled()
    let committedContext: unknown
    try {
      committedContext = await coordinator.refreshCurrentContext?.()
    } catch {
      // Backend activation already succeeded. Keep its success response as
      // the commit event if the follow-up read is temporarily unavailable.
      committedContext = undefined
    }
    notifySiteContextChanged(committedContext || activation || {
      site_id: target.siteId,
      display_name: target.displayName,
    })
    try {
      await coordinator.refreshTraySiteState?.()
    } catch {
      // The Backend remains authoritative; a later status refresh will make
      // the Tray converge without turning a committed switch into a failure.
    }
    return 'completed'
  } catch (cause) {
    if (metadataPublished) notifySiteSwitchMetadata(target, 'rollback')
    if (cause instanceof SiteSwitchCancelled) return 'cancelled'
    if (checkpoint) {
      try {
        await coordinator.restoreWorkspace(checkpoint)
      } catch {
        // Preserve the activation or managed Backend restart error.
      }
    }
    throw cause
  } finally {
    coordinator.onSwitchingChanged?.(false)
  }
}
